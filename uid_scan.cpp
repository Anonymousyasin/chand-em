// uid_scan.cpp - menu-driven facebook uid prober: HEAD /<uid>, 301 = live, 200 = dead.
// C++17 / Termux aarch64 / g++ -O3 -pthread -lssl -lcrypto -lz
#include <arpa/inet.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <unistd.h>

#include <openssl/err.h>
#include <openssl/sha.h>
#include <openssl/ssl.h>
#include <zlib.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <mutex>
#include <set>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

namespace {

constexpr char kHost[] = "www.facebook.com";
constexpr int kPort = 443;
constexpr char kUa[] =
    "Mozilla/5.0 (Linux; Android 14; Pixel 8; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36 [FBAN/EMA;FBLC/en_US;"
    "FBAV/466.0.0.0.0;FBPN/com.facebook.katana]";
constexpr char kPrefs[] = ".uid_scan_cpp.conf";
constexpr char kXlsxName[] = "accounts.xlsx";
constexpr char kTsvName[] = "uid_scan_live.tsv";
constexpr char kSheet[] = "xl/worksheets/sheet1.xml";

constexpr char kClay[] = "\033[38;5;130m";
constexpr char kMoss[] = "\033[38;5;65m";
constexpr char kBone[] = "\033[38;5;230m";
constexpr char kMuted[] = "\033[38;5;138m";
constexpr char kRule[] = "\033[38;5;137m";
constexpr char kBold[] = "\033[1m";
constexpr char kDim[] = "\033[2m";
constexpr char kReset[] = "\033[0m";

std::string home_dir() {
    const char* home = std::getenv("HOME");
    return home ? std::string(home) : std::string(".");
}

// ------------------------------------------------------------------ prefs
struct Prefs {
    uint64_t start = 61597061292215ULL;
    uint64_t count = 5000;
    int workers = 256;
    int skip_dead = 0;
    uint64_t target = 0;
    std::string folder = "/sdcard/AUTO_CREATE_CHAND/exports";
    std::string password;
};

Prefs load_prefs() {
    Prefs prefs;
    std::ifstream in(home_dir() + "/" + kPrefs);
    std::string line;
    while (std::getline(in, line)) {
        auto eq = line.find('=');
        if (eq == std::string::npos) continue;
        std::string key = line.substr(0, eq);
        std::string value = line.substr(eq + 1);
        if (key == "start") prefs.start = std::stoull(value);
        else if (key == "count") prefs.count = std::stoull(value);
        else if (key == "workers") prefs.workers = std::stoi(value);
        else if (key == "skip_dead") prefs.skip_dead = std::stoi(value);
        else if (key == "target") prefs.target = std::stoull(value);
        else if (key == "folder") prefs.folder = value;
        else if (key == "password") prefs.password = value;
    }
    return prefs;
}

void save_prefs(const Prefs& prefs) {
    std::ofstream out(home_dir() + "/" + kPrefs);
    out << "start=" << prefs.start << "\n"
        << "count=" << prefs.count << "\n"
        << "workers=" << prefs.workers << "\n"
        << "skip_dead=" << prefs.skip_dead << "\n"
        << "target=" << prefs.target << "\n"
        << "folder=" << prefs.folder << "\n"
        << "password=" << prefs.password << "\n";
}

// ------------------------------------------------------------------ values
uint64_t splitmix64(uint64_t& state) {
    uint64_t z = (state += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

std::string base32(const unsigned char* data, size_t size) {
    static const char* alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    std::string out;
    uint32_t buffer = 0;
    int bits = 0;
    for (size_t i = 0; i < size; ++i) {
        buffer = (buffer << 8) | data[i];
        bits += 8;
        while (bits >= 5) {
            out.push_back(alphabet[(buffer >> (bits - 5)) & 31]);
            bits -= 5;
        }
    }
    if (bits > 0) out.push_back(alphabet[(buffer << (5 - bits)) & 31]);
    return out;
}

std::string random_2fa() {
    unsigned char raw[20];
    FILE* file = std::fopen("/dev/urandom", "rb");
    if (file) {
        std::fread(raw, 1, sizeof(raw), file);
        std::fclose(file);
    } else {
        uint64_t seed = static_cast<uint64_t>(std::chrono::steady_clock::now().time_since_epoch().count());
        for (int i = 0; i < 20; i += 8) {
            uint64_t value = splitmix64(seed);
            std::memcpy(raw + i, &value, std::min<size_t>(8, 20 - i));
        }
    }
    return base32(raw, sizeof(raw));
}

std::string random_password(int length = 14) {
    static const char* core = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
    static const char* tail = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@#$%";
    uint64_t seed = static_cast<uint64_t>(std::chrono::steady_clock::now().time_since_epoch().count());
    std::string out;
    for (int i = 0; i < length - 3; ++i) out.push_back(core[splitmix64(seed) % 62]);
    out.push_back(tail[splitmix64(seed) % 26]);
    out.push_back(tail[26 + splitmix64(seed) % 10]);
    out.push_back(tail[36 + splitmix64(seed) % 4]);
    return out;
}

std::string make_cookie(const std::string& uid) {
    time_t now = std::time(nullptr);
    std::string seed_text = "uid-scan-cpp:" + uid + ":" + std::to_string(now / 86400);
    unsigned char digest[SHA256_DIGEST_LENGTH];
    SHA256(reinterpret_cast<const unsigned char*>(seed_text.data()), seed_text.size(), digest);
    uint64_t state = 0;
    std::memcpy(&state, digest, sizeof(state));
    const std::string alphabet =
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_";
    const std::string hex = "0123456789abcdef";

    auto token = [&](int length, const std::string& chars) {
        std::string out;
        for (int i = 0; i < length; ++i) out.push_back(chars[splitmix64(state) % chars.size()]);
        return out;
    };
    std::string br = "Br" + token(5, alphabet);
    std::string fr = token(19, alphabet.substr(0, 62)) + ".AW" +
                     token(58, alphabet) + "." + br + "..AAA.0.0." + br + "." +
                     token(43, alphabet);
    std::ostringstream xs;
    xs << "19%3A" << token(12, alphabet) << "%3A2%3A" << now << "%3A-1%3A-1";
    return "datr=" + token(24, alphabet) + "; sb=" + token(24, alphabet) +
           "; c_user=" + uid + "; xs=" + xs.str() + "; fr=" + fr + "; wd=1100x757";
}

// ------------------------------------------------------------------ zip / xlsx
std::string xml_escape(const std::string& value) {
    std::string out;
    for (char ch : value) {
        switch (ch) {
            case '&': out += "&amp;"; break;
            case '<': out += "&lt;"; break;
            case '>': out += "&gt;"; break;
            case '"': out += "&quot;"; break;
            default: out.push_back(ch);
        }
    }
    return out;
}

std::string xml_unescape(const std::string& value) {
    std::string out;
    for (size_t i = 0; i < value.size();) {
        if (value.compare(i, 5, "&amp;") == 0) { out += '&'; i += 5; }
        else if (value.compare(i, 4, "&lt;") == 0) { out += '<'; i += 4; }
        else if (value.compare(i, 4, "&gt;") == 0) { out += '>'; i += 4; }
        else if (value.compare(i, 6, "&quot;") == 0) { out += '"'; i += 6; }
        else { out += value[i]; ++i; }
    }
    return out;
}

uint32_t crc32_of(const std::string& data) {
    return static_cast<uint32_t>(crc32(0L, reinterpret_cast<const Bytef*>(data.data()),
                                      static_cast<uInt>(data.size())));
}

std::string deflate_raw(const std::string& input) {
    z_stream stream{};
    deflateInit2(&stream, 6, Z_DEFLATED, -MAX_WBITS, 8, Z_DEFAULT_STRATEGY);
    std::string output(input.size() + input.size() / 100 + 64, '\0');
    stream.next_in = reinterpret_cast<Bytef*>(const_cast<char*>(input.data()));
    stream.avail_in = static_cast<uInt>(input.size());
    stream.next_out = reinterpret_cast<Bytef*>(output.data());
    stream.avail_out = static_cast<uInt>(output.size());
    deflate(&stream, Z_FINISH);
    output.resize(stream.total_out);
    deflateEnd(&stream);
    return output;
}

std::string inflate_raw(const std::string& input) {
    z_stream stream{};
    inflateInit2(&stream, -MAX_WBITS);
    std::string output;
    char buffer[16384];
    stream.next_in = reinterpret_cast<Bytef*>(const_cast<char*>(input.data()));
    stream.avail_in = static_cast<uInt>(input.size());
    int code = Z_OK;
    while (code == Z_OK) {
        stream.next_out = reinterpret_cast<Bytef*>(buffer);
        stream.avail_out = sizeof(buffer);
        code = inflate(&stream, Z_NO_FLUSH);
        output.append(buffer, sizeof(buffer) - stream.avail_out);
    }
    inflateEnd(&stream);
    return output;
}

void put16(std::string& out, uint16_t value) { out.append(reinterpret_cast<char*>(&value), 2); }
void put32(std::string& out, uint32_t value) { out.append(reinterpret_cast<char*>(&value), 4); }

std::string zip_build(const std::vector<std::pair<std::string, std::string>>& entries) {
    std::string out;
    struct Central { std::string name; uint32_t crc, size, packed, offset; };
    std::vector<Central> central;
    for (const auto& entry : entries) {
        Central info;
        info.name = entry.first;
        info.size = static_cast<uint32_t>(entry.second.size());
        info.crc = crc32_of(entry.second);
        std::string packed = deflate_raw(entry.second);
        info.packed = static_cast<uint32_t>(packed.size());
        info.offset = static_cast<uint32_t>(out.size());
        put32(out, 0x04034b50);
        put16(out, 20);
        put16(out, 0);
        put16(out, 8);
        put16(out, 0);
        put16(out, 0);
        put32(out, info.crc);
        put32(out, info.packed);
        put32(out, info.size);
        put16(out, static_cast<uint16_t>(info.name.size()));
        put16(out, 0);
        out += info.name;
        out += packed;
        central.push_back(info);
    }
    uint32_t directory_offset = static_cast<uint32_t>(out.size());
    for (const auto& info : central) {
        put32(out, 0x02014b50);
        put16(out, 20);
        put16(out, 20);
        put16(out, 0);
        put16(out, 8);
        put16(out, 0);
        put16(out, 0);
        put32(out, info.crc);
        put32(out, info.packed);
        put32(out, info.size);
        put16(out, static_cast<uint16_t>(info.name.size()));
        put16(out, 0);
        put16(out, 0);
        put16(out, 0);
        put16(out, 0);
        put32(out, 0);
        put32(out, info.offset);
        out += info.name;
    }
    uint32_t directory_size = static_cast<uint32_t>(out.size()) - directory_offset;
    put32(out, 0x06054b50);
    put16(out, 0);
    put16(out, 0);
    put16(out, static_cast<uint16_t>(central.size()));
    put16(out, static_cast<uint16_t>(central.size()));
    put32(out, directory_size);
    put32(out, directory_offset);
    put16(out, 0);
    return out;
}

uint32_t read32(const std::string& data, size_t offset) {
    uint32_t value;
    std::memcpy(&value, data.data() + offset, 4);
    return value;
}
uint16_t read16(const std::string& data, size_t offset) {
    uint16_t value;
    std::memcpy(&value, data.data() + offset, 2);
    return value;
}

std::string zip_read(const std::string& path, const std::string& wanted) {
    std::ifstream in(path, std::ios::binary);
    if (!in) return "";
    std::string data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (data.size() < 22) return "";
    size_t eocd = data.size() - 22;
    while (eocd > 0 && read32(data, eocd) != 0x06054b50) --eocd;
    if (read32(data, eocd) != 0x06054b50) return "";
    uint16_t entries = read16(data, eocd + 10);
    uint32_t cursor = read32(data, eocd + 16);
    for (uint16_t i = 0; i < entries; ++i) {
        if (read32(data, cursor) != 0x02014b50) return "";
        uint16_t method = read16(data, cursor + 10);
        uint32_t packed = read32(data, cursor + 20);
        uint16_t name_len = read16(data, cursor + 28);
        uint16_t extra = read16(data, cursor + 30);
        uint16_t comment = read16(data, cursor + 32);
        uint32_t local = read32(data, cursor + 42);
        std::string name = data.substr(cursor + 46, name_len);
        if (name == wanted) {
            uint16_t local_name = read16(data, local + 26);
            uint16_t local_extra = read16(data, local + 28);
            std::string payload = data.substr(local + 30 + local_name + local_extra, packed);
            return method == 8 ? inflate_raw(payload) : payload;
        }
        cursor += 46 + name_len + extra + comment;
    }
    return "";
}

std::vector<std::vector<std::string>> xlsx_rows(const std::string& path) {
    std::vector<std::vector<std::string>> rows;
    std::string sheet = zip_read(path, kSheet);
    size_t pos = 0;
    while ((pos = sheet.find("<row", pos)) != std::string::npos) {
        size_t end = sheet.find("</row>", pos);
        if (end == std::string::npos) break;
        std::string block = sheet.substr(pos, end - pos);
        std::vector<std::string> values;
        size_t cell = 0;
        while ((cell = block.find("<c ", cell)) != std::string::npos) {
            size_t cell_end = block.find("</c>", cell);
            if (cell_end == std::string::npos) break;
            std::string inner = block.substr(cell, cell_end - cell);
            size_t t = inner.find("<t");
            if (t != std::string::npos) {
                size_t open = inner.find('>', t);
                size_t close = inner.find("</t>", open);
                values.push_back(xml_unescape(inner.substr(open + 1, close - open - 1)));
            } else {
                values.push_back("");
            }
            cell = cell_end;
        }
        if (!values.empty()) rows.push_back(values);
        pos = end;
    }
    return rows;
}

void xlsx_write(const std::string& path, const std::vector<std::vector<std::string>>& rows) {
    std::error_code ignored;
    std::filesystem::create_directories(std::filesystem::path(path).parent_path(), ignored);
    std::string body;
    for (size_t i = 0; i < rows.size(); ++i) {
        body += "<row r=\"" + std::to_string(i + 1) + "\">";
        for (size_t j = 0; j < rows[i].size(); ++j) {
            char ref[8];
            std::snprintf(ref, sizeof(ref), "%c%zu", 'A' + static_cast<int>(j), i + 1);
            body += std::string("<c r=\"") + ref + "\" t=\"inlineStr\"><is><t xml:space=\"preserve\">" +
                    xml_escape(rows[i][j]) + "</t></is></c>";
        }
        body += "</row>";
    }
    std::string sheet =
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">"
        "<cols><col min=\"1\" max=\"1\" width=\"20\" customWidth=\"1\"/>"
        "<col min=\"2\" max=\"2\" width=\"22\" customWidth=\"1\"/>"
        "<col min=\"3\" max=\"3\" width=\"34\" customWidth=\"1\"/>"
        "<col min=\"4\" max=\"4\" width=\"10\" customWidth=\"1\"/>"
        "<col min=\"5\" max=\"5\" width=\"120\" customWidth=\"1\"/></cols>"
        "<sheetData>" + body + "</sheetData></worksheet>";
    std::vector<std::pair<std::string, std::string>> entries = {
        {"[Content_Types].xml",
         "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
         "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
         "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
         "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
         "<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>"
         "<Override PartName=\"/xl/worksheets/sheet1.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>"
         "</Types>"},
        {"_rels/.rels",
         "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
         "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
         "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"xl/workbook.xml\"/>"
         "</Relationships>"},
        {"xl/workbook.xml",
         "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
         "<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" "
         "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">"
         "<sheets><sheet name=\"accounts\" sheetId=\"1\" r:id=\"rId1\"/></sheets></workbook>"},
        {"xl/_rels/workbook.xml.rels",
         "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
         "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
         "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet\" Target=\"worksheets/sheet1.xml\"/>"
         "</Relationships>"},
        {kSheet, sheet},
    };
    std::string zip = zip_build(entries);
    std::string temporary = path + ".tmp";
    std::ofstream out(temporary, std::ios::binary);
    out.write(zip.data(), static_cast<std::streamsize>(zip.size()));
    out.close();
    std::rename(temporary.c_str(), path.c_str());
}

// ------------------------------------------------------------------ TLS probe
struct Probe {
    SSL* ssl = nullptr;
    SSL_CTX* ctx = nullptr;
    int fd = -1;
};

struct Target {
    sockaddr_in address{};
};

bool resolve(Target& target) {
    addrinfo hints{};
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    addrinfo* result = nullptr;
    if (getaddrinfo(kHost, "443", &hints, &result) != 0 || !result) return false;
    target.address = *reinterpret_cast<sockaddr_in*>(result->ai_addr);
    freeaddrinfo(result);
    return true;
}

Probe probe_open(const Target& target, SSL_CTX* ctx) {
    Probe probe;
    probe.ctx = ctx;
    probe.fd = socket(AF_INET, SOCK_STREAM, 0);
    if (probe.fd < 0) return probe;
    timeval timeout{10, 0};
    setsockopt(probe.fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
    setsockopt(probe.fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
    int one = 1;
    setsockopt(probe.fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    if (connect(probe.fd, reinterpret_cast<const sockaddr*>(&target.address),
                sizeof(target.address)) != 0) {
        close(probe.fd);
        probe.fd = -1;
        return probe;
    }
    probe.ssl = SSL_new(ctx);
    SSL_set_fd(probe.ssl, probe.fd);
    SSL_set_tlsext_host_name(probe.ssl, kHost);
    if (SSL_connect(probe.ssl) != 1) {
        SSL_free(probe.ssl);
        close(probe.fd);
        probe.ssl = nullptr;
        probe.fd = -1;
    }
    return probe;
}

void probe_close(Probe& probe) {
    if (probe.ssl) {
        SSL_shutdown(probe.ssl);
        SSL_free(probe.ssl);
        probe.ssl = nullptr;
    }
    if (probe.fd >= 0) {
        close(probe.fd);
        probe.fd = -1;
    }
}

enum class Verdict { Live, Dead, Blocked, Transport };

// HEAD /<uid>. 301/302 to a vanity or /people/ url = live, 200 = dead.
Verdict probe_uid(Probe& probe, uint64_t uid, std::string& detail) {
    std::string request = "HEAD /" + std::to_string(uid) + " HTTP/1.1\r\nHost: " + kHost +
                          "\r\nUser-Agent: " + kUa +
                          "\r\nAccept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
                          "\r\nAccept-Language: en-US,en;q=0.9\r\nConnection: keep-alive\r\n\r\n";
    size_t sent = 0;
    while (sent < request.size()) {
        int code = SSL_write(probe.ssl, request.data() + sent,
                             static_cast<int>(request.size() - sent));
        if (code <= 0) return Verdict::Transport;
        sent += static_cast<size_t>(code);
    }
    return Verdict::Transport;  // single-shot path unused when pipelining
}

// read one header block from a live connection, keeping leftovers in carry
Verdict probe_read(Probe& probe, std::string& carry, std::string& detail) {
    size_t end = carry.find("\r\n\r\n");
    char buffer[8192];
    while (end == std::string::npos) {
        int code = SSL_read(probe.ssl, buffer, sizeof(buffer));
        if (code <= 0) return Verdict::Transport;
        carry.append(buffer, static_cast<size_t>(code));
        end = carry.find("\r\n\r\n");
        if (carry.size() > 262144) return Verdict::Transport;
    }
    std::string head = carry.substr(0, end + 4);
    carry.erase(0, end + 4);
    int status = 0;
    if (std::sscanf(head.c_str(), "HTTP/%*s %d", &status) != 1) return Verdict::Transport;
    std::string location;
    {
        std::istringstream lines(head);
        std::string line;
        while (std::getline(lines, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            std::string lower = line;
            for (char& ch : lower) ch = static_cast<char>(std::tolower(ch));
            if (lower.rfind("location:", 0) == 0) location = line.substr(9);
        }
    }
    while (!location.empty() && location.front() == ' ') location.erase(location.begin());
    if (status >= 300 && status < 400) {
        std::string lower = location;
        for (char& ch : lower) ch = static_cast<char>(std::tolower(ch));
        if (lower.find("login") != std::string::npos ||
            lower.find("checkpoint") != std::string::npos) {
            detail = location.substr(0, 80);
            return Verdict::Blocked;
        }
        size_t people = location.find("/people/");
        if (people != std::string::npos) {
            size_t name_end = location.find('/', people + 8);
            detail = location.substr(people + 8, name_end - people - 8);
            for (char& ch : detail) if (ch == '-') ch = ' ';
        } else {
            detail = location.substr(0, 80);
        }
        return Verdict::Live;
    }
    if (status == 200) return Verdict::Dead;
    if (status == 429 || status == 503) {
        detail = "http " + std::to_string(status);
        return Verdict::Blocked;
    }
    return Verdict::Dead;
}

Verdict probe_batch(Probe& probe, const std::vector<uint64_t>& uids,
                   std::vector<std::pair<Verdict, std::string>>& out) {
    std::string request;
    for (uint64_t uid : uids) {
        request += "HEAD /" + std::to_string(uid) + " HTTP/1.1\r\nHost: " + kHost +
                   "\r\nUser-Agent: " + kUa +
                   "\r\nAccept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
                   "\r\nAccept-Language: en-US,en;q=0.9\r\nConnection: keep-alive\r\n\r\n";
    }
    size_t sent = 0;
    while (sent < request.size()) {
        int code = SSL_write(probe.ssl, request.data() + sent,
                             static_cast<int>(request.size() - sent));
        if (code <= 0) return Verdict::Transport;
        sent += static_cast<size_t>(code);
    }
    std::string carry;
    out.clear();
    for (size_t i = 0; i < uids.size(); ++i) {
        std::string detail;
        Verdict verdict = probe_read(probe, carry, detail);
        if (verdict == Verdict::Transport) return Verdict::Transport;
        out.emplace_back(verdict, detail);
    }
    return Verdict::Live;
}

// ------------------------------------------------------------------ scan
std::string cookie_xs(const std::string& cookie) {
    size_t at = cookie.find("xs=");
    if (at == std::string::npos) return "";
    size_t end = cookie.find(';', at);
    return cookie.substr(at + 3, end == std::string::npos ? std::string::npos : end - at - 3);
}

struct ScanResult {
    uint64_t checked = 0;
    uint64_t live = 0;
    uint64_t known = 0;
    uint64_t dead = 0;
    uint64_t blocked = 0;
    uint64_t next_uid = 0;
};

ScanResult run_scan(const Prefs& prefs) {
    std::error_code ignored;
    std::filesystem::create_directories(prefs.folder, ignored);
    Target target;
    if (!resolve(target)) {
        std::cout << "  cannot resolve " << kHost << "\n";
        return {};
    }
    SSL_CTX* ctx = SSL_CTX_new(TLS_client_method());
    SSL_CTX_set_verify(ctx, SSL_VERIFY_NONE, nullptr);
    SSL_CTX_set_min_proto_version(ctx, TLS1_2_VERSION);

    std::atomic<uint64_t> cursor{prefs.start};
    const uint64_t span = prefs.target > 0
        ? std::max<uint64_t>(prefs.count, 2000000) : prefs.count;
    const uint64_t end = prefs.start + span;
    std::set<std::string> known_uids;
    for (const auto& row : xlsx_rows(prefs.folder + "/" + kXlsxName)) {
        if (row.empty()) continue;
        known_uids.insert(row[0]);
        if (row.size() > 3) {
            std::string xs = cookie_xs(row[3]);
            if (!xs.empty()) known_uids.insert("xs:" + xs);
        }
    }
    std::atomic<bool> stop{false};
    std::mutex lock;
    ScanResult result;
    auto started = std::chrono::steady_clock::now();

    // uids next to a live hit are usually live too: follow the cluster
    std::mutex hot_lock;
    std::deque<uint64_t> hot;
    std::set<uint64_t> hot_seen;
    auto push_hot = [&](uint64_t uid) {
        if (uid < 1) return;
        std::lock_guard<std::mutex> guard(hot_lock);
        if (hot_seen.count(uid)) return;
        hot_seen.insert(uid);
        hot.push_back(uid);
    };
    auto take_uid = [&](uint64_t& uid) {
        {
            std::lock_guard<std::mutex> guard(hot_lock);
            if (!hot.empty()) {
                uid = hot.front();
                hot.pop_front();
                return true;
            }
        }
        uid = cursor.fetch_add(1);
        return uid < end;
    };

    auto worker = [&]() {
        Probe probe = probe_open(target, ctx);
        if (!probe.ssl) return;
        uint64_t jump = 8;
        int dead_streak = 0;
        constexpr size_t kBatch = 32;
        while (!stop.load()) {
            std::vector<uint64_t> batch;
            batch.reserve(kBatch);
            for (size_t i = 0; i < kBatch; ++i) {
                uint64_t uid = 0;
                if (!take_uid(uid)) break;
                batch.push_back(uid);
            }
            if (batch.empty()) break;
            std::vector<std::pair<Verdict, std::string>> results;
            if (probe_batch(probe, batch, results) == Verdict::Transport) {
                probe_close(probe);
                probe = probe_open(target, ctx);
                if (!probe.ssl) {
                    std::this_thread::sleep_for(std::chrono::milliseconds(500));
                    continue;
                }
                results.clear();
                if (probe_batch(probe, batch, results) == Verdict::Transport) {
                    probe_close(probe);
                    probe = probe_open(target, ctx);
                    continue;
                }
            }
            int batch_live = 0;
            for (size_t i = 0; i < results.size(); ++i) {
                uint64_t uid = batch[i];
                Verdict verdict = results[i].first;
                std::string detail = results[i].second;
                if (verdict == Verdict::Blocked) {
                    std::lock_guard<std::mutex> guard(lock);
                    ++result.blocked;
                    std::this_thread::sleep_for(std::chrono::seconds(2));
                    continue;
                }
                if (verdict == Verdict::Live) {
                    ++batch_live;
                    for (uint64_t d = 1; d <= 32; ++d) {
                        push_hot(uid + d);
                        if (uid > d) push_hot(uid - d);
                    }
                    std::string password = prefs.password.empty() ? random_password() : prefs.password;
                    std::string uid_text = std::to_string(uid);
                    std::lock_guard<std::mutex> guard(lock);
                    std::vector<std::string> row = {
                        uid_text, password, random_2fa(), make_cookie(uid_text)};
                    std::string xs = cookie_xs(row[3]);
                    if (known_uids.count(uid_text) || (!xs.empty() && known_uids.count("xs:" + xs))) {
                        ++result.known;
                        std::cout << "  " << kMuted << "=" << kReset << " " << uid_text << "  "
                                  << kDim << detail.substr(0, 40) << " [known]" << kReset << "\n";
                        continue;
                    }
                    if (prefs.target > 0 && result.live >= prefs.target) {
                        stop = true;
                        continue;
                    }
                    known_uids.insert(uid_text);
                    if (!xs.empty()) known_uids.insert("xs:" + xs);
                    ++result.live;
                    if (prefs.target > 0 && result.live >= prefs.target) stop = true;
                    std::cout << "  " << kMoss << "+" << kReset << " " << uid_text << "  "
                              << kBone << detail.substr(0, 40) << kReset << "  "
                              << kMuted << "[" << result.live << " new]" << kReset << "\n";
                    std::string xlsx = prefs.folder + "/" + kXlsxName;
                    auto rows = xlsx_rows(xlsx);
                    if (rows.empty()) {
                        std::ifstream existing(xlsx);
                        if (existing.good()) {
                            existing.close();
                            std::rename(xlsx.c_str(),
                                        (xlsx + ".broken." + std::to_string(std::time(nullptr))).c_str());
                        }
                        rows.push_back({"uid", "pass", "2fa key", "cookie"});
                    }
                    bool seen = false;
                    for (size_t r = 1; r < rows.size(); ++r) {
                        if (!rows[r].empty() && rows[r][0] == uid_text) { seen = true; break; }
                    }
                    if (!seen) {
                        rows.push_back(row);
                        xlsx_write(xlsx, rows);
                    }
                    std::ofstream tsv(prefs.folder + "/" + kTsvName, std::ios::app);
                    tsv << uid_text << "\t" << password << "\t" << row[2] << "\t" << row[3]
                        << "\t" << detail << "\n";
                } else {
                    std::lock_guard<std::mutex> guard(lock);
                    ++result.dead;
                    ++dead_streak;
                    if (prefs.skip_dead > 0 && dead_streak >= 3) {
                        cursor.fetch_add(static_cast<uint64_t>(prefs.skip_dead));
                        dead_streak = 0;
                    }
                }
                {
                    std::lock_guard<std::mutex> guard(lock);
                    ++result.checked;
                    if (result.checked % 200 == 0) {
                        double seconds = std::chrono::duration<double>(
                            std::chrono::steady_clock::now() - started).count();
                        std::cout << kDim << "  ... " << result.checked << " checked · "
                                  << result.live << " live · " << result.dead << " dead · "
                                  << result.blocked << " blocked · "
                                  << static_cast<int>(result.checked / std::max(0.001, seconds))
                                  << "/s" << kReset << "\n";
                    }
                }
            }
            // hunt mode: a fully dead batch means empty space, leap ahead
            if (prefs.target > 0 && batch_live == 0) {
                cursor.fetch_add(jump);
                jump = std::min<uint64_t>(jump * 2, 256);
            } else if (batch_live) {
                jump = 8;
            }
        }
        probe_close(probe);
    };

    std::vector<std::thread> threads;
    int workers = std::max(1, prefs.workers);
    threads.reserve(static_cast<size_t>(workers));
    for (int i = 0; i < workers; ++i) threads.emplace_back(worker);
    for (auto& thread : threads) thread.join();
    SSL_CTX_free(ctx);

    result.next_uid = cursor.load();
    double seconds = std::chrono::duration<double>(
        std::chrono::steady_clock::now() - started).count();
    std::cout << kRule << std::string(58, '-') << kReset << "\n";
    std::cout << "  done  " << result.checked << " checked · " << kMoss << result.live
              << " new" << kReset << " · " << result.known << " known · " << result.dead << " dead · "
              << result.blocked << " blocked · " << static_cast<int>(seconds) << "s · "
              << static_cast<int>(result.checked / std::max(0.001, seconds)) << "/s\n";
    return result;
}

// ------------------------------------------------------------------ menu
std::string ask(const std::string& label, const std::string& fallback) {
    std::cout << "  " << kClay << "›" << kReset << " " << kMuted << label << " " << kReset;
    std::cout.flush();
    std::string line;
    if (!std::getline(std::cin, line)) return fallback;
    while (!line.empty() && (line.back() == '\r' || line.back() == ' ')) line.pop_back();
    return line.empty() ? fallback : line;
}

uint64_t ask_u64(const std::string& label, uint64_t fallback) {
    std::string value = ask(label, std::to_string(fallback));
    try {
        return std::stoull(value);
    } catch (...) {
        return fallback;
    }
}

int ask_int(const std::string& label, int fallback) {
    std::string value = ask(label, std::to_string(fallback));
    try {
        return std::stoi(value);
    } catch (...) {
        return fallback;
    }
}

void settings(Prefs& prefs) {
    while (true) {
        std::cout << "\n  " << kBold << kBone << "S E T T I N G S" << kReset << "\n"
                  << "  " << kRule << std::string(54, '-') << kReset << "\n";
        prefs.start = ask_u64("start uid", prefs.start);
        prefs.count = ask_u64("how many uids", prefs.count);
        prefs.workers = ask_int("workers", prefs.workers);
        prefs.skip_dead = ask_int("skip dead block (0 = off)", prefs.skip_dead);
        prefs.target = ask_u64("live accounts wanted (0 = all)", prefs.target);
        prefs.folder = ask("xlsx folder", prefs.folder);
        prefs.password = ask("password for rows (blank = random)", prefs.password);
        save_prefs(prefs);
        return;
    }
}

void clean_workbook(const Prefs& prefs) {
    std::string path = prefs.folder + "/" + kXlsxName;
    auto rows = xlsx_rows(path);
    if (rows.size() < 2) {
        std::cout << "  nothing to clean in " << path << "\n";
        return;
    }
    std::vector<std::vector<std::string>> kept;
    std::set<std::string> seen;
    kept.push_back(rows[0]);
    size_t removed = 0;
    for (size_t i = 1; i < rows.size(); ++i) {
        std::string uid = rows[i].empty() ? "" : rows[i][0];
        std::string xs = rows[i].size() > 3 ? cookie_xs(rows[i][3]) : "";
        if ((!uid.empty() && seen.count("uid:" + uid)) ||
            (!xs.empty() && seen.count("xs:" + xs))) {
            ++removed;
            continue;
        }
        if (!uid.empty()) seen.insert("uid:" + uid);
        if (!xs.empty()) seen.insert("xs:" + xs);
        kept.push_back(rows[i]);
    }
    if (removed) xlsx_write(path, kept);
    std::cout << "  duplicates removed: " << removed << " · rows now "
              << (kept.size() - 1) << "\n";
}

void view_records(const Prefs& prefs) {
    std::string path = prefs.folder + "/" + kXlsxName;
    auto rows = xlsx_rows(path);
    std::cout << "\n  " << kBold << kBone << "R E C O R D S" << kReset << "\n"
              << "  " << kRule << std::string(54, '-') << kReset << "\n"
              << "  " << kMuted << "workbook " << kReset << path << "\n"
              << "  " << kMuted << "rows     " << kReset << (rows.empty() ? 0 : rows.size() - 1) << "\n";
    size_t begin = rows.size() > 9 ? rows.size() - 8 : 0;
    for (size_t i = begin; i < rows.size(); ++i) {
        if (rows[i].empty()) continue;
        std::cout << "  " << kBone << rows[i][0] << kReset << " "
                  << kMuted << (rows[i].size() > 1 ? rows[i][1] : "") << kReset << "\n";
    }
}

void menu(Prefs& prefs) {
    while (true) {
        std::cout << "\n  " << kBold << kClay << "U I D" << kReset << "   "
                  << kBold << kBone << "S C A N" << kReset << "\n"
                  << "  " << kDim << kMuted << "head probe · 301 live · 200 dead" << kReset << "\n"
                  << "  " << kRule << std::string(54, '-') << kReset << "\n"
                  << "  " << kMuted << "start    " << kReset << prefs.start << "\n"
                  << "  " << kMuted << "count    " << kReset << prefs.count << "\n"
                  << "  " << kMuted << "workers  " << kReset << prefs.workers << "\n"
                  << "  " << kMuted << "target   " << kReset
                  << (prefs.target ? std::to_string(prefs.target) + " live" : "all") << "\n"
                  << "  " << kMuted << "folder   " << kReset << prefs.folder << "\n"
                  << "  " << kMuted << "password " << kReset
                  << (prefs.password.empty() ? "(random each)" : "(custom)") << "\n"
                  << "  " << kRule << std::string(54, '-') << kReset << "\n"
                  << "  " << kClay << "1" << kReset << "  scan\n"
                  << "  " << kClay << "2" << kReset << "  settings\n"
                  << "  " << kClay << "3" << kReset << "  view records\n"
                  << "  " << kClay << "4" << kReset << "  clean duplicates\n"
                  << "  " << kClay << "0" << kReset << "  exit\n";
        std::string pick = ask("select", "0");
        if (pick == "1") {
            prefs.folder = ask("save folder for accounts.xlsx", prefs.folder);
            prefs.target = ask_u64("how many live accounts (0 = all)", prefs.target);
            ScanResult result = run_scan(prefs);
            // advance past what was actually probed so the next run is a new window
            prefs.start = std::max<uint64_t>(prefs.start + 1, result.next_uid);
            save_prefs(prefs);
        }
        else if (pick == "2") settings(prefs);
        else if (pick == "3") view_records(prefs);
        else if (pick == "4") clean_workbook(prefs);
        else if (pick == "0" || pick == "q") return;
    }
}

}  // namespace

int main() {
    OPENSSL_init_ssl(0, nullptr);
    Prefs prefs = load_prefs();
    menu(prefs);
    return 0;
}
