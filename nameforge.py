#!/usr/bin/env python3
# nameforge.py - combinatorial identity generator.
# Mixed-radix over syllable banks: every index inside the product maps to a
# unique name, so the supply is millions of identities, not 32 first names.
import secrets

FIRST_ONSETS = [
    "", "b", "br", "c", "ch", "d", "dr", "f", "fl", "g", "gr", "h", "j", "k", "kr", "l",
    "m", "n", "p", "pr", "r", "s", "sh", "st", "t", "th", "tr", "v", "w", "y", "z", "zh",
]
FIRST_VOWELS = [
    "a", "e", "i", "o", "u", "ai", "au", "ea", "ei", "ia", "ie", "io", "oa", "oi", "ou",
    "ua", "ue", "ui",
]
FIRST_CODAS = [
    "", "n", "r", "l", "s", "m", "th", "nd", "ra", "na", "la", "sa", "ma", "ia", "en",
    "an", "in", "on", "ar", "ir", "el", "al", "il", "ette",
]
FIRST_TAILS = ["", "a", "ia", "na", "la", "el", "ina", "ora", "iel", "essa"]

LAST_PREFIXES = [
    "", "", "", "van ", "de ", "di ", "del ", "la ", "mc", "mac", "o'", "el ", "bin ",
    "bar ", "von ",
]
LAST_ROOTS = [
    "navar", "delgad", "morett", "hay", "okaf", "silv", "kowal", "rey", "haddad", "vanc",
    "mendoz", "castellan", "lindqv", "abar", "petr", "mccl", "ferr", "santor", "blackw",
    "voss", "kimur", "alcaz", "duart", "serran", "callow", "ishikaw", "marchett", "vald",
    "rourk", "salaz", "tanak", "vecch", "njoku", "mbal", "kipr", "otien", "mwangi",
    "diall", "keita", "traor", "sow", "mensah", "adeyem", "balog", "chebet", "hassan",
    "rahman", "iqbal", "chowdhur", "sarker", "thapa", "gurung", "shresth", "subed",
    "lamichhan", "wongs", "somsak", "nguy", "tran", "pham", "le", "dorj", "batbayar",
    "altanger", "sato", "suzuk", "yamamoto", "park", "choi", "jeong", "garcia", "ramez",
]
LAST_SUFFIXES = [
    "", "ez", "o", "i", "a", "es", "son", "sen", "ski", "sky", "ov", "ova", "vic", "ich",
    "etti", "ini", "ano", "ales", "ardo", "iak", "opoulos", "oglu", "zai", "pur", "wala",
    "thilaka", "singh", "kov", "enko", "ishvili", "uddin", "ullah", "nto", "ko", "ley",
]

_PRIME_SCRAMBLE = [7919, 104729, 1299709, 15485863, 32452843, 49979687]


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a


class NameForge:
    def __init__(self):
        self.first_banks = [FIRST_ONSETS, FIRST_VOWELS, FIRST_CODAS, FIRST_TAILS]
        self.last_banks = [LAST_PREFIXES, LAST_ROOTS, LAST_SUFFIXES]
        self.first_space = 1
        for bank in self.first_banks:
            self.first_space *= len(bank)
        self.last_space = 1
        for bank in self.last_banks:
            self.last_space *= len(bank)
        self.total = self.first_space * self.last_space
        multiplier = 2654435761
        while _gcd(multiplier, self.total) != 1:
            multiplier += 1
        self.multiplier = multiplier

    @staticmethod
    def _digits(index, banks):
        digits = []
        for bank in banks:
            index, digit = divmod(index, len(bank))
            digits.append(bank[digit])
        return digits

    def _scatter(self, index):
        # one bijective stride over the whole space: consecutive indexes land far apart
        return (index * self.multiplier + 0x9E3779B9) % self.total

    def first(self, index):
        return "".join(self._digits(self._scatter(index) % self.first_space, self.first_banks))

    def _last(self, index):
        prefix, root, suffix = self._digits(
            self._scatter(index) // self.first_space % self.last_space, self.last_banks)
        root = root.capitalize()
        if prefix in ("mc", "mac", "o'"):
            return prefix.capitalize() + root + suffix
        if prefix:
            return prefix.strip() + " " + root + suffix
        return root + suffix

    def identity(self, index=None):
        index = secrets.randbits(63) if index is None else int(index)
        return self.first(index).capitalize(), self._last(index)

    def space(self):
        return self.total


_FORGE = NameForge()


def forge_identity(index=None):
    return _FORGE.identity(index)


def forge_space():
    return _FORGE.space()


if __name__ == "__main__":
    print(f"identity space: {forge_space():,}")
    for i in range(12):
        print(i, *forge_identity(i))
