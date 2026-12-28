"""A QR code for a short address: version 3, level M, up to 42 bytes.

One size is all that is needed, and it keeps this to one block of data. The
names are those of ISO/IEC 18004.
"""
SIZE = 29
LONGEST = 42
_DATA, _CHECK = 44, 26      # codewords


def _times(a: int, b: int) -> int:
    """Multiply in the field of 256 that Reed and Solomon's sums use."""
    out = 0
    while b:
        if b & 1:
            out ^= a
        a = a << 1 ^ (0x11d if a & 0x80 else 0)
        b >>= 1
    return out


def _check(data: list[int]) -> list[int]:
    by, root = [0] * (_CHECK - 1) + [1], 1
    for _i in range(_CHECK):
        by = [_times(c, root) ^ after for c, after in zip(by, [*by[1:], 0])]
        root = _times(root, 2)
    left = [0] * _CHECK
    for word in data:
        first = word ^ left[0]
        left = [c ^ _times(b, first) for c, b in zip([*left[1:], 0], by)]
    return left


def _codewords(text: str) -> list[int]:
    said = text.encode()
    if len(said) > LONGEST:
        raise ValueError('too long for this size of code')
    bits = f'0100{len(said):08b}' + ''.join(f'{b:08b}' for b in said) + '0000'
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [0xec, 0x11] * _DATA
    return data[:_DATA] + _check(data[:_DATA])


def matrix(text: str) -> list[list[bool]]:
    """Rows of squares, True for a dark one, without the margin of four that
    has to be left round them."""
    grid: list[list[bool | None]] = [[None] * SIZE for _y in range(SIZE)]

    def square(x: int, y: int, rings: tuple[int, ...]) -> None:
        """A mark of squares in one another; `rings` are the dark ones."""
        reach = max(rings) + (3 in rings)       # a corner's has a light edge
        for dy in range(-reach, reach + 1):
            for dx in range(-reach, reach + 1):
                if 0 <= x + dx < SIZE and 0 <= y + dy < SIZE:
                    grid[y + dy][x + dx] = max(abs(dx), abs(dy)) in rings
    for i in range(SIZE):
        grid[6][i] = grid[i][6] = i % 2 == 0
    for x, y in ((3, 3), (SIZE - 4, 3), (3, SIZE - 4)):
        square(x, y, (0, 1, 3))
    square(22, 22, (0, 2))

    # Level M and mask 0, as the standard spells them.
    for i, dark in enumerate(reversed('101010000010010')):
        x, y = ((8, i + (i > 5)) if i < 8 else (15 - i - (i > 8), 8))
        grid[y][x] = dark == '1'
        x, y = (SIZE - 1 - i, 8) if i < 8 else (8, SIZE - 15 + i)
        grid[y][x] = dark == '1'
    grid[SIZE - 8][8] = True

    bits = iter(''.join(f'{w:08b}' for w in _codewords(text)))
    up = True
    for right in (*range(SIZE - 1, 6, -2), 5, 3, 1):
        for y in (range(SIZE - 1, -1, -1) if up else range(SIZE)):
            for x in (right, right - 1):
                if grid[y][x] is None:
                    grid[y][x] = (next(bits, '0') == '1') ^ ((x + y) % 2 == 0)
        up = not up
    return [[bool(dark) for dark in row] for row in grid]
