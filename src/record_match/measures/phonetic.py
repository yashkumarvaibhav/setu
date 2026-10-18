"""C§15.3: ordinary word Soundex and a separately labelled numeric-run extension."""

from itertools import groupby

from .config import DEFAULT_CONFIG, MeasureConfig
from .results import PhoneticRun, PlateSoundexResult, SoundexResult

_CODES = {
    c: digit
    for letters, digit in (
        ("BFPV", "1"),
        ("CGJKQSXZ", "2"),
        ("DT", "3"),
        ("L", "4"),
        ("MN", "5"),
        ("R", "6"),
    )
    for c in letters
}


def soundex(word: str | None, *, config: MeasureConfig = DEFAULT_CONFIG) -> SoundexResult:
    code: str | None = None
    if word is not None:
        if any(not (c.isascii() and c.isalpha()) for c in word):
            raise ValueError("word Soundex accepts ASCII letters only; tokenize separately")
        upper = word.upper()
        code = ""
        if upper:
            digits = []
            previous = _CODES.get(upper[0], "")
            for char in upper[1:]:
                if char in "HW":
                    continue  # removed, so they do not separate equal consonant codes
                digit = _CODES.get(char, "")
                if digit and digit != previous:
                    digits.append(digit)
                previous = digit  # vowels (including Y) reset the run
            code = upper[0] + ("".join(digits) + "000")[:3]
    return SoundexResult(
        code=code,
        missing=word is None,
        config_version=config.version,
        config_digest=config.digest,
        explanation=(
            "Missing input: no phonetic code."
            if word is None
            else "Uppercase ASCII word Soundex; retain initial, H/W removed; AEIOUY separate "
            "runs, first-letter code suppresses the next equal code; 3 digits padded/truncated. "
            "Phonetic equality is not literal identity; present empty word yields empty code."
        ),
    )


def plate_soundex(
    plate: str | None,
    *,
    config: MeasureConfig = DEFAULT_CONFIG,
) -> PlateSoundexResult:
    runs: list[PhoneticRun] = []
    if plate is not None:
        if any(not (c.isascii() and c.isalnum()) for c in plate):
            raise ValueError("plate Soundex accepts ASCII alphanumerics; normalize separately")
        for is_digit, group in groupby(plate, key=str.isdigit):
            raw = "".join(group)
            if is_digit:
                runs.append(PhoneticRun("digits", raw, raw))
            else:
                code = soundex(raw, config=config).code
                assert code is not None
                runs.append(PhoneticRun("letters", raw, code))
    return PlateSoundexResult(
        code="|".join(("D:" if r.kind == "digits" else "L:") + r.code for r in runs)
        if plate is not None
        else None,
        runs=tuple(runs) if plate is not None else None,
        missing=plate is None,
        config_version=config.version,
        config_digest=config.digest,
        explanation=(
            "Missing input: no phonetic code."
            if plate is None
            else "Plate extension: L:word-Soundex per letter run, D:literal numeric run "
            "including leading zeros; labelled runs separated by |. "
            "Code collisions are not literal plate equality or identity evidence."
        ),
    )
