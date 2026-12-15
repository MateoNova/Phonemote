#!/usr/bin/env python3
"""Pure-Python QR code generator (standard library only).

Built for the Phonemote server: it turns the phone access link into a QR served as
SVG (`/api/qr`) and into ASCII art for the console.

Byte mode, error-correction levels L/M/Q/H, versions 1 to 10 (up to 213 bytes
with level M). No external dependencies.
"""
from __future__ import annotations

MAX_VERSION = 10
LEVELS = "LMQH"

# For each version and level: (error-correction codewords per block,
# [(number of blocks, data codewords per block), ...]).
BLOCKS = {
    1: {"L": (7, [(1, 19)]), "M": (10, [(1, 16)]), "Q": (13, [(1, 13)]), "H": (17, [(1, 9)])},
    2: {"L": (10, [(1, 34)]), "M": (16, [(1, 28)]), "Q": (22, [(1, 22)]), "H": (28, [(1, 16)])},
    3: {"L": (15, [(1, 55)]), "M": (26, [(1, 44)]), "Q": (18, [(2, 17)]), "H": (22, [(2, 13)])},
    4: {"L": (20, [(1, 80)]), "M": (18, [(2, 32)]), "Q": (26, [(2, 24)]), "H": (16, [(4, 9)])},
    5: {"L": (26, [(1, 108)]), "M": (24, [(2, 43)]), "Q": (18, [(2, 15), (2, 16)]), "H": (22, [(2, 11), (2, 12)])},
    6: {"L": (18, [(2, 68)]), "M": (16, [(4, 27)]), "Q": (24, [(4, 19)]), "H": (28, [(4, 15)])},
    7: {"L": (20, [(2, 78)]), "M": (18, [(4, 31)]), "Q": (18, [(2, 14), (4, 15)]), "H": (26, [(4, 13), (1, 14)])},
    8: {"L": (24, [(2, 97)]), "M": (22, [(2, 38), (2, 39)]), "Q": (22, [(4, 18), (2, 19)]), "H": (26, [(4, 14), (2, 15)])},
    9: {"L": (30, [(2, 116)]), "M": (22, [(3, 36), (2, 37)]), "Q": (20, [(4, 16), (4, 17)]), "H": (24, [(4, 12), (4, 13)])},
    10: {"L": (18, [(2, 68), (2, 69)]), "M": (26, [(4, 43), (1, 44)]), "Q": (24, [(6, 19), (2, 20)]), "H": (28, [(6, 15), (2, 16)])},
}

TOTAL_CODEWORDS = {1: 26, 2: 44, 3: 70, 4: 100, 5: 134, 6: 172, 7: 196, 8: 242, 9: 292, 10: 346}

# Centers of the alignment patterns (excluding the ones that clash with finders).
ALIGNMENT = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

# Leftover bits at the end of the codeword sequence (width of the "remainder" area).
REMAINDERS = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}

# Error-correction level bits in the format information: L=01, M=00, Q=11, H=10.
LEVEL_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}

MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
)


class QRError(ValueError):
    """Data or level not supported by the generator."""


# ---------------------------------------------------------------------------
# GF(256) arithmetic and Reed-Solomon codes
# ---------------------------------------------------------------------------

def _gf_tables() -> tuple[list[int], list[int]]:
    """Build the GF(256) exponent and logarithm lookup tables.

    Uses the AES primitive polynomial ``0x11D``. ``exp[i]`` holds ``x**i``
    and ``log[exp[i]] == i``; the exponent table is doubled to 512 entries
    so multiplication can index past 255.

    Returns:
        A ``(exp, log)`` pair of lookup tables.
    """
    exp = [0] * 512
    log = [0] * 256
    value = 1
    for i in range(255):
        exp[i] = value
        log[value] = i
        value <<= 1
        if value & 0x100:
            value ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_GF_EXP, _GF_LOG = _gf_tables()


def _gf_mul(a: int, b: int) -> int:
    """Multiply two GF(256) elements via the log/exp tables.

    Zero is handled specially because it has no logarithm.

    Args:
        a: First factor (0-255).
        b: Second factor (0-255).

    Returns:
        The product ``a * b`` in GF(256).
    """
    return 0 if a == 0 or b == 0 else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _generator(degree: int) -> list[int]:
    """Return the Reed-Solomon generator polynomial of the given degree.

    The polynomial is the product of ``(x - a**i)`` for ``i`` in
    ``0..degree-1``, stored as GF(256) coefficients with the constant
    term first.

    Args:
        degree: Number of error-correction codewords (polynomial degree).

    Returns:
        ``degree + 1`` coefficients, constant term first.
    """
    poly = [1]
    for i in range(degree):
        new = [0] * (len(poly) + 1)
        root = _GF_EXP[i]
        for j, coef in enumerate(poly):
            new[j] ^= coef
            new[j + 1] ^= _gf_mul(coef, root)
        poly = new
    return poly


def _ec_codewords(data: list[int], number: int) -> list[int]:
    """Compute the Reed-Solomon error-correction codewords for ``data``.

    Treats ``data`` as polynomial coefficients and returns the remainder
    of dividing it (shifted up by ``number`` terms) by the generator
    polynomial.

    Args:
        data: The data codewords.
        number: Number of error-correction codewords to produce.

    Returns:
        ``number`` error-correction codewords.
    """
    generator = _generator(number)
    remainder = [0] * number
    for byte in data:
        factor = byte ^ remainder[0]
        remainder = remainder[1:] + [0]
        if factor:
            for i in range(number):
                remainder[i] ^= _gf_mul(generator[i + 1], factor)
    return remainder


# ---------------------------------------------------------------------------
# Data encoding
# ---------------------------------------------------------------------------

def _data_codewords(version: int, level: str) -> int:
    """Total data-codeword capacity for a version and level.

    Sums ``blocks * data`` over every block group in ``BLOCKS``.

    Args:
        version: QR version (1-10).
        level: Error-correction level (one of ``"LMQH"``).

    Returns:
        The number of data codewords available in that version/level.
    """
    return sum(number * data for number, data in BLOCKS[version][level][1])


def byte_capacity(level: str = "M", version: int | None = None) -> int:
    """Maximum data bytes that fit at the given level (and version).

    Accounts for the 4 mode bits and the 8/16-bit length counter;
    ``version=None`` means the largest supported version.

    Args:
        level: Error-correction level (``"L"``/``"M"``/``"Q"``/``"H"``).
        version: QR version (1-10), or ``None`` for the maximum.

    Returns:
        The byte capacity.

    Raises:
        QRError: If ``level`` is not a valid level.
    """
    if level not in LEVEL_BITS:
        raise QRError(f"invalid level: {level}")
    if version is not None:
        # 4 mode bits + length counter (8 bits up to v9, 16 from v10).
        header = 12 if version <= 9 else 20
        return max(0, (_data_codewords(version, level) * 8 - header) // 8)
    return byte_capacity(level, MAX_VERSION)


def _choose_version(length: int, level: str) -> int:
    """Pick the smallest version that holds ``length`` bytes.

    Args:
        length: Number of bytes to encode.
        level: Error-correction level.

    Returns:
        The smallest QR version (1-10) with enough capacity.

    Raises:
        QRError: If the data does not fit in any supported version.
    """
    for version in range(1, MAX_VERSION + 1):
        if length <= byte_capacity(level, version):
            return version
    raise QRError(
        f"data too long: {length} bytes (maximum {byte_capacity(level)} with level {level})"
    )


def _codeword_stream(version: int, data: bytes, level: str) -> list[int]:
    """Encode the data into the byte-mode codeword stream.

    Builds the mode indicator (``0100``), the length counter, the data
    bits, the terminator and the 0xEC/0x11 pad codewords up to capacity.

    Args:
        version: QR version.
        data: The raw bytes to encode.
        level: Error-correction level.

    Returns:
        Exactly ``capacity`` codewords for the version/level.

    Raises:
        QRError: If the data exceeds the version's capacity.
    """
    capacity = _data_codewords(version, level)
    limit = capacity * 8
    bits: list[int] = [0, 1, 0, 0]  # byte mode (0100)
    # Length counter: 8 bits for versions 1-9, 16 bits from version 10 on
    # (most significant bit first).
    width = 8 if version <= 9 else 16
    for i in range(width - 1, -1, -1):
        bits.append((len(data) >> i) & 1)
    for byte in data:
        for i in range(7, -1, -1):
            bits.append((byte >> i) & 1)
    if len(bits) > limit:
        raise QRError("the data does not fit in the chosen version")
    bits.extend([0] * min(4, limit - len(bits)))  # terminator
    while len(bits) % 8:
        bits.append(0)
    codewords = [int("".join(str(b) for b in bits[i:i + 8]), 2) for i in range(0, len(bits), 8)]
    padding = (0xEC, 0x11)
    i = 0
    while len(codewords) < capacity:
        codewords.append(padding[i % 2])
        i += 1
    return codewords


def _final_codewords(version: int, level: str, data: list[int]) -> list[int]:
    """Split into blocks, add correction, and interleave.

    Data is split per the block table, each block gets its Reed-Solomon
    codewords, and everything is interleaved data-then-correction.

    Args:
        version: QR version.
        level: Error-correction level.
        data: The data codewords (all blocks concatenated).

    Returns:
        The full interleaved codeword sequence.

    Raises:
        QRError: If the block split or total count is inconsistent.
    """
    ec_len, groups = BLOCKS[version][level]
    blocks: list[tuple[list[int], list[int]]] = []
    position = 0
    for number, block_data in groups:
        for _ in range(number):
            part = data[position:position + block_data]
            position += block_data
            blocks.append((part, _ec_codewords(part, ec_len)))
    if position != len(data):
        raise QRError("wrong block split")
    max_data = max(len(part) for part, _ in blocks)
    output: list[int] = []
    for i in range(max_data):
        for part, _ in blocks:
            if i < len(part):
                output.append(part[i])
    for i in range(ec_len):
        for _, ec in blocks:
            output.append(ec[i])
    if len(output) != TOTAL_CODEWORDS[version]:
        raise QRError("wrong codeword count")
    return output


# ---------------------------------------------------------------------------
# Matrix: function patterns, data, masks
# ---------------------------------------------------------------------------

def _bits(codewords: list[int], version: int) -> list[int]:
    """Flatten codewords into an MSB-first bit stream.

    Appends the version's remainder zeros so the stream fills the
    matrix's data modules.

    Args:
        codewords: The interleaved codewords.
        version: QR version (used for the remainder width).

    Returns:
        A flat list of bits, most significant bit of each codeword first.
    """
    bits: list[int] = []
    for codeword in codewords:
        for i in range(7, -1, -1):
            bits.append((codeword >> i) & 1)
    bits.extend([0] * REMAINDERS[version])
    return bits


def _finder_pattern(matrix: list[list[bool]], func: list[list[bool]], row: int, column: int) -> None:
    """Draw a 7x7 finder pattern plus its separator at ``(row, column)``.

    Marks the finder and the surrounding one-module separator as
    function modules and fills the dark rings of the 7x7 finder; cells
    outside the matrix are skipped.

    Args:
        matrix: The module matrix being built.
        func: The function-module reservation matrix.
        row: Top row of the 7x7 finder.
        column: Left column of the 7x7 finder.
    """
    for r in range(-1, 8):
        for c in range(-1, 8):
            rr, cc = row + r, column + c
            if not (0 <= rr < len(matrix) and 0 <= cc < len(matrix)):
                continue
            func[rr][cc] = True
            dark = (
                0 <= r <= 6 and 0 <= c <= 6
                and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4))
            )
            matrix[rr][cc] = dark


def _alignment_patterns(matrix: list[list[bool]], func: list[list[bool]], version: int) -> None:
    """Draw every alignment pattern for the version.

    Skips the three positions that would overlap the finder patterns
    and fills each 5x5 alignment pattern (dark ring, light middle, dark
    center).

    Args:
        matrix: The module matrix being built.
        func: The function-module reservation matrix.
        version: QR version (selects the alignment centers).
    """
    centers = ALIGNMENT[version]
    n = len(matrix)
    for row in centers:
        for column in centers:
            if (row == 6 and column == 6) or (row == 6 and column == n - 7) or (
                row == n - 7 and column == 6
            ):
                continue
            for r in range(-2, 3):
                for c in range(-2, 3):
                    func[row + r][column + c] = True
                    matrix[row + r][column + c] = max(abs(r), abs(c)) != 1


def _format_info(level: str, mask: int) -> list[int]:
    """Compute the 15 format-information bits for a level and mask.

    BCH-encodes the 5-bit ``(level, mask)`` value (generator ``0x537``)
    and XORs with the fixed mask ``0x5412``.

    Args:
        level: Error-correction level.
        mask: Mask pattern index (0-7).

    Returns:
        15 bits, most significant first.
    """
    data = (LEVEL_BITS[level] << 3) | mask
    remainder = data << 10
    for i in range(4, -1, -1):
        if remainder & (1 << (i + 10)):
            remainder ^= 0x537 << i
    return [(((data << 10) | remainder) ^ 0x5412) >> i & 1 for i in range(14, -1, -1)]


def _draw_format(matrix: list[list[bool]], level: str, mask: int) -> None:
    """Write both copies of the format information into the matrix.

    Places the 15 bits around the top-left finder and split between the
    bottom-left and top-right corners, plus the fixed dark module.

    Args:
        matrix: The module matrix (already masked).
        level: Error-correction level.
        mask: Mask pattern index (0-7).
    """
    bits = _format_info(level, mask)
    inverted = bits[::-1]  # bits[0] = least significant format bit (as in the spec)
    n = len(matrix)
    # First copy, around the top-left finder.
    for i in range(6):
        matrix[i][8] = bool(inverted[i])       # column 8, rows 0..5
    matrix[7][8] = bool(inverted[6])
    matrix[8][8] = bool(inverted[7])
    matrix[8][7] = bool(inverted[8])
    for i in range(9, 15):
        matrix[8][14 - i] = bool(inverted[i])  # row 8, columns 5..0
    # Second copy, split between bottom-left and top-right.
    for i in range(8):
        matrix[8][n - 1 - i] = bool(inverted[i])
    for i in range(8, 15):
        matrix[n - 15 + i][8] = bool(inverted[i])
    matrix[n - 8][8] = True  # dark module


def _draw_version(matrix: list[list[bool]], version: int) -> None:
    """Write the version information for versions 7 and above.

    BCH-encodes the 6-bit version (generator ``0x1F25``) into 18 bits
    and places them in the two blocks beside the top-right and
    bottom-left finders.

    Args:
        matrix: The module matrix.
        version: QR version (no-op below version 7).
    """
    if version < 7:
        return
    remainder = version << 12
    for i in range(5, -1, -1):
        if remainder & (1 << (i + 12)):
            remainder ^= 0x1F25 << i
    bits = (version << 12) | remainder
    n = len(matrix)
    for i in range(18):
        bit = (bits >> i) & 1 == 1
        row = i // 3
        column = n - 11 + i % 3
        matrix[row][column] = bit
        matrix[column][row] = bit


def _place_data(matrix: list[list[bool]], func: list[list[bool]], bits: list[int]) -> None:
    """Zigzag the data bits into the non-function modules.

    Walks two-module columns right-to-left, alternating upward and
    downward, skipping the vertical timing column and any function
    module.

    Args:
        matrix: The module matrix being built.
        func: The function-module reservation matrix.
        bits: The flattened data bit stream.
    """
    n = len(matrix)
    index = 0
    column = n - 1
    upward = True
    while column > 0:
        if column == 6:  # timing column: skip it
            column -= 1
        rows = range(n - 1, -1, -1) if upward else range(n)
        for row in rows:
            for c in (column, column - 1):
                if func[row][c]:
                    continue
                matrix[row][c] = bool(bits[index]) if index < len(bits) else False
                index += 1
        upward = not upward
        column -= 2


def _apply_mask(matrix: list[list[bool]], func: list[list[bool]], mask: int) -> None:
    """XOR the given mask pattern over the data modules.

    Function modules (and the format/version areas) are left untouched.

    Args:
        matrix: The module matrix being built.
        func: The function-module reservation matrix.
        mask: Mask pattern index (0-7).
    """
    rule = MASKS[mask]
    for row in range(len(matrix)):
        for column in range(len(matrix)):
            if not func[row][column] and rule(row, column):
                matrix[row][column] = not matrix[row][column]


def _penalty(matrix: list[list[bool]]) -> int:
    """Score a masked matrix with the four QR mask-penalty rules.

    Rule 1: runs of 5+ same-color modules (``3 + run - 5`` each).
    Rule 2: 2x2 same-color blocks (3 each).
    Rule 3: 1:1:3:1:1 finder-like patterns with a 4-module light border
    (40 each).
    Rule 4: dark-module proportion deviation from 50% (10 per 5%).

    Args:
        matrix: The fully drawn and masked module matrix.

    Returns:
        The total penalty score.
    """
    n = len(matrix)
    total = 0

    # Rule 1: runs of 5 or more modules of the same color.
    for line in list(matrix) + [list(column) for column in zip(*matrix)]:
        color = line[0]
        run = 1
        for current in line[1:]:
            if current == color:
                run += 1
            else:
                if run >= 5:
                    total += 3 + run - 5
                color = current
                run = 1
        if run >= 5:
            total += 3 + run - 5

    # Rule 2: 2x2 blocks of the same color.
    for row in range(n - 1):
        for column in range(n - 1):
            if (
                matrix[row][column]
                == matrix[row][column + 1]
                == matrix[row + 1][column]
                == matrix[row + 1][column + 1]
            ):
                total += 3

    # Rule 3: finder-like patterns (1:1:3:1:1 with 4 light modules beside them).
    pattern = (True, False, True, True, True, False, True)
    for line in list(matrix) + [list(column) for column in zip(*matrix)]:
        for start in range(n - 6):
            if tuple(line[start:start + 7]) == pattern:
                before = line[max(0, start - 4):start]
                after = line[start + 7:start + 11]
                if len(before) == 4 and not any(before):
                    total += 40
                if len(after) == 4 and not any(after):
                    total += 40

    # Rule 4: proportion of dark modules.
    dark = sum(sum(row) for row in matrix)
    proportion = dark * 100 / (n * n)
    total += abs(int(proportion) - 50) // 5 * 10
    return total


def _build(version: int, text: bytes, level: str) -> tuple[list[list[bool]], list[list[bool]]]:
    """Build the unmasked matrix with all function patterns and data.

    Draws finders, timing and alignment patterns, reserves the format
    and version positions, and places the data bits. No mask or format
    bits are applied yet.

    Args:
        version: QR version.
        text: The bytes to encode.
        level: Error-correction level.

    Returns:
        A ``(matrix, func)`` pair: the module matrix and the function-
        module reservation matrix.
    """
    qr_data = _final_codewords(version, level, _codeword_stream(version, text, level))
    bits = _bits(qr_data, version)
    n = 4 * version + 17
    qr_matrix = [[False] * n for _ in range(n)]
    func = [[False] * n for _ in range(n)]

    # Finders (with their separators).
    _finder_pattern(qr_matrix, func, 0, 0)
    _finder_pattern(qr_matrix, func, 0, n - 7)
    _finder_pattern(qr_matrix, func, n - 7, 0)
    # Timing.
    for i in range(8, n - 8):
        func[6][i] = True
        qr_matrix[6][i] = i % 2 == 0
        func[i][6] = True
        qr_matrix[i][6] = i % 2 == 0
    # Alignment.
    _alignment_patterns(qr_matrix, func, version)
    # Reserve the format-information positions (two copies).
    for i in range(6):
        func[i][8] = True
        func[8][i] = True
    func[7][8] = True
    func[8][7] = True
    func[8][8] = True
    for i in range(8):
        func[8][n - 1 - i] = True
    for i in range(8, 15):
        func[n - 15 + i][8] = True
    func[n - 8][8] = True
    if version >= 7:
        for i in range(18):
            row = i // 3
            column = n - 11 + i % 3
            func[row][column] = True
            func[column][row] = True

    _place_data(qr_matrix, func, bits)
    return qr_matrix, func


def _candidates(version: int, text: bytes, level: str) -> list[tuple[int, int, list[list[bool]]]]:
    """Build the 8 masked candidates for a version/level.

    Each candidate is masked, gets its format and version information
    drawn, and is scored by ``_penalty``.

    Args:
        version: QR version.
        text: The bytes to encode.
        level: Error-correction level.

    Returns:
        A list of ``(mask, penalty, matrix)`` tuples, one per mask.
    """
    qr_matrix, func = _build(version, text, level)
    candidates = []
    for mask in range(8):
        candidate = [row[:] for row in qr_matrix]
        _apply_mask(candidate, func, mask)
        _draw_format(candidate, level, mask)
        _draw_version(candidate, version)
        candidates.append((mask, _penalty(candidate), candidate))
    return candidates


def matrix(data: bytes | str, level: str = "M") -> list[list[bool]]:
    """Return the module matrix of the QR code (``True`` = dark).

    Encodes ``data``, picks the version, and selects the mask with the
    lowest penalty score.

    Args:
        data: The payload as ``str`` (UTF-8 encoded) or ``bytes``.
        level: Error-correction level (default ``"M"``).

    Returns:
        A square ``bool`` matrix where ``True`` marks dark modules.

    Raises:
        QRError: If ``level`` is invalid or the data is too long.
    """
    if level not in LEVEL_BITS:
        raise QRError(f"invalid level: {level}")
    text = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    version = _choose_version(len(text), level)
    candidates = _candidates(version, text, level)
    return min(candidates, key=lambda candidate: candidate[1])[2]


# ---------------------------------------------------------------------------
# Outputs: SVG and ASCII
# ---------------------------------------------------------------------------

def svg(data: bytes | str, level: str = "M", scale: int = 8, border: int = 4) -> str:
    """Return an SVG string of the QR code, ready to embed.

    Dark modules are merged into horizontal runs and emitted as a
    single path over a white background, inside the requested quiet
    zone.

    Args:
        data: The payload as ``str`` (UTF-8 encoded) or ``bytes``.
        level: Error-correction level (default ``"M"``).
        scale: Pixel size of one module (default 8).
        border: Quiet-zone width in modules (default 4).

    Returns:
        The complete SVG document as a string.
    """
    m = matrix(data, level)
    n = len(m)
    side = (n + 2 * border) * scale
    paths: list[str] = []
    for row in range(n):
        column = 0
        while column < n:
            if not m[row][column]:
                column += 1
                continue
            start = column
            while column < n and m[row][column]:
                column += 1
            x = (start + border) * scale
            y = (row + border) * scale
            width = (column - start) * scale
            paths.append(f"M{x} {y}h{width}v{scale}h-{width}z")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{side}" height="{side}" '
        f'viewBox="0 0 {side} {side}" role="img" aria-label="QR code">'
        f'<rect width="{side}" height="{side}" fill="#ffffff"/>'
        f'<path fill="#000000" d="{"".join(paths)}"/></svg>\n'
    )


def ascii(data: bytes | str, level: str = "M", border: int = 2) -> str:
    """Render the QR code as ASCII art for the console.

    Each module is two spaces (light) or ``"██"`` (dark), so cells stay
    roughly square in a terminal.

    Args:
        data: The payload as ``str`` (UTF-8 encoded) or ``bytes``.
        level: Error-correction level (default ``"M"``).
        border: Quiet-zone width in modules (default 2).

    Returns:
        The multi-line ASCII art string.
    """
    m = matrix(data, level)
    n = len(m)
    lines: list[str] = []
    light = ["  "] * (n + 2 * border)
    for _ in range(border):
        lines.append("".join(light))
    for row in range(n):
        line = ["  "] * border
        for column in range(n):
            line.append("██" if m[row][column] else "  ")
        line.extend(light[:border])
        lines.append("".join(line))
    for _ in range(border):
        lines.append("".join(light))
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover - manual utility
    import sys

    text = " ".join(sys.argv[1:]) or "https://example.com"
    print(ascii(text))
