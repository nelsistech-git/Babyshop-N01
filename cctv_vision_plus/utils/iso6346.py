# -*- coding: utf-8 -*-
"""ISO 6346 shipping-container number helpers (pure Python, no Odoo imports).

Format: OOO U NNNNNN C   (owner code, equipment category, 6-digit serial, check digit)
plus an optional 4-character size/type code such as 22G1 or 45G1.
"""
import re

# letter values: A=10, B=12, C=13 ... (multiples of 11 are skipped)
_LETTER_VALUES = {}
_v = 10
for _ch in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
    if _v % 11 == 0:
        _v += 1
    _LETTER_VALUES[_ch] = _v
    _v += 1

CATEGORIES = {'U': 'Freight container', 'J': 'Detachable equipment', 'Z': 'Trailer / chassis'}
LENGTH_FT = {'1': 10, '2': 20, '3': 30, '4': 40, 'B': 24, 'C': 24, 'G': 41, 'H': 43, 'L': 45, 'M': 48, 'N': 49, 'P': 53}
HEIGHT = {'0': '8 ft', '2': '8 ft 6 in', '4': '9 ft', '5': '9 ft 6 in (high cube)', '6': 'over 9 ft 6 in',
          '8': '4 ft 3 in (half height)', '9': 'under 4 ft'}
TYPE_GROUPS = {'G': 'General purpose', 'V': 'Ventilated', 'B': 'Bulk', 'R': 'Reefer (refrigerated)',
               'H': 'Insulated / heated', 'U': 'Open top', 'S': 'Named cargo', 'P': 'Platform / flat rack',
               'T': 'Tank', 'A': 'Air / surface'}

# characters OCR engines commonly confuse
_LETTER_TO_DIGIT = {'O': '0', 'Q': '0', 'D': '0', 'I': '1', 'L': '1', 'Z': '2', 'S': '5', 'B': '8', 'G': '6', 'T': '7'}
_DIGIT_TO_LETTER = {'0': 'O', '1': 'I', '2': 'Z', '5': 'S', '8': 'B', '6': 'G'}
_DIGIT_LOOKALIKES = {'1': '7', '7': '1', '3': '8', '8': '36', '5': '6', '6': '58', '0': '8', '2': '7', '9': '4', '4': '9'}


def normalize(text):
    """'eitu 050978 0' -> 'EITU0509780' (letters and digits only, upper-case)."""
    return re.sub(r'[^A-Z0-9]', '', (text or '').upper())


def check_digit(first10):
    """ISO 6346 check digit for the first 10 characters (owner+category+serial). Returns int 0-9 or None."""
    first10 = normalize(first10)
    if len(first10) != 10 or not first10[:4].isalpha() or not first10[4:].isdigit():
        return None
    total = 0
    for i, ch in enumerate(first10):
        value = _LETTER_VALUES[ch] if ch.isalpha() else int(ch)
        total += value * (2 ** i)
    return (total % 11) % 10


def is_valid(number):
    number = normalize(number)
    if len(number) != 11 or not number[:4].isalpha() or number[3] not in CATEGORIES or not number[4:].isdigit():
        return False
    return check_digit(number[:10]) == int(number[10])


def split(number):
    """Return dict(owner, category, serial, check) for an 11-char number, or None."""
    number = normalize(number)
    if len(number) != 11:
        return None
    return {'owner': number[:3], 'category': number[3], 'serial': number[4:10], 'check': number[10]}


def pretty(number):
    parts = split(number)
    if not parts:
        return normalize(number)
    return '%s%s %s %s' % (parts['owner'], parts['category'], parts['serial'], parts['check'])


def decode_size_type(code):
    """'22G1' -> {'length_ft': 20, 'height': '8 ft 6 in', 'type': 'General purpose'}; unknown parts are None."""
    code = normalize(code)
    if len(code) != 4:
        return {'length_ft': None, 'height': None, 'type': None}
    return {'length_ft': LENGTH_FT.get(code[0]), 'height': HEIGHT.get(code[1]), 'type': TYPE_GROUPS.get(code[2])}


def repair(raw):
    """Fix typical OCR confusions (O/0, I/1, S/5, B/8 ...) in a raw reading.

    Returns (number, status): 'valid' (as read, check digit matches), 'repaired' (look-alike
    correction made it valid) or 'invalid' (best effort; the check digit still does not match,
    so a person should review it).
    """
    text = normalize(raw)
    if len(text) < 11:
        return text, 'invalid'
    text = text[:11]
    if is_valid(text):
        return text, 'valid'
    chars = []
    for i, ch in enumerate(text):
        if i < 4:   # owner code + category are letters
            ch = ch if ch.isalpha() else _DIGIT_TO_LETTER.get(ch, ch)
        else:       # serial + check digit are digits
            ch = ch if ch.isdigit() else _LETTER_TO_DIGIT.get(ch, ch)
        chars.append(ch)
    cand = ''.join(chars)
    if is_valid(cand):
        return cand, 'repaired'
    if cand[:4].isalpha() and cand[4:].isdigit():
        for i in range(4, 11):      # one wrong digit: try look-alikes
            for alt in _DIGIT_LOOKALIKES.get(cand[i], ''):
                trial = cand[:i] + alt + cand[i + 1:]
                if is_valid(trial):
                    return trial, 'repaired'
    return cand, 'invalid'
