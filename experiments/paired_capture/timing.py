"""T030. Offline sensitivity check for moving PNG work past the second read.

The four aggregate request traces do not identify device acquisition time,
compression, transport or image age. No component is measured on the phone here.
"""

from fractions import Fraction
from typing import NamedTuple


class Window(NamedTuple):
    foreground_before: int
    screenshot: int
    foreground_after: int
    source_after: int
    extra_guard: int
    residual: int


# All values in ms. Extra guards were present in the last two windows only.
OBSERVED = (
    Window(625, 8467, 586, 1947, 0, 33),
    Window(449, 5426, 544, 2282, 0, 33),
    Window(624, 3339, 442, 2115, 488, 41),
    Window(439, 3289, 444, 2387, 441, 41),
)


def scenario(row, deferred_share, delta_ms=0):
    """Return a hypothetical sampling interval, never the whole request time.

    Assume the same bitmap acquisition time. Retain every foreground check,
    the post-XML request and the residual. The first XML completed before the
    measured window. Delta absorbs any changes to these assumptions,
    including moving the XML timestamp boundaries from host to phone.
    """
    if not 0 <= deferred_share <= 1:
        raise ValueError("invalid share")
    new = sum(row) - row.screenshot * deferred_share + delta_ms
    if new < 0:
        raise ValueError("inconsistent timing assumptions")
    return new


def self_check():
    assert tuple(map(sum, OBSERVED)) == (11658, 8734, 7049, 7041)
    assert tuple(map(sum, zip(*OBSERVED))) == (2137, 20521, 2016, 8731, 929, 148)
    for row in OBSERVED:
        p = Fraction(500, row.screenshot)
        assert scenario(row, p, 500) == sum(row)
        assert scenario(row, 0, 500) > sum(row)
        assert scenario(row, 1) == sum(row) - row.screenshot
        for share in (0, Fraction(1, 4), Fraction(1, 2), Fraction(3, 4), 1):
            interval = scenario(row, share)
            assert scenario(row, 1) <= interval <= sum(row)
            # A virtual clock counts deferred work after the post-XML timestamp.
            assert interval + share * row.screenshot == sum(row)


def main():
    self_check()
    total = sum(map(sum, OBSERVED))
    shots = sum(r.screenshot for r in OBSERVED)
    print(f"实测四窗共 {total} ms，截图请求 {shots} ms，占 {shots / total:.1%}。")
    print("旧窗为主机两次 XML 返回之间。实验先在设备读树、取位图、再读树，再编码和传输。")
    print("情景窗口 = 旧窗 − p × 截图请求耗时 + Δ。p 为可后移的比例，Δ 为其余净变化。")
    print("下表单位为毫秒，仅改变 p，固定 Δ 为零。端点只给出数学范围。")
    print("窗口   实测旧窗   p=0%    p=25%   p=50%   p=75%   p=100%")
    for i, row in enumerate(OBSERVED):
        values = [scenario(row, Fraction(k, 4)) for k in range(5)]
        print(f"{i+1:>4} {sum(row):>9}", *(f"{float(v):>8.2f}" for v in values))
    print("若 Δ 为 +500 ms，各窗缩短所需 p 须高于以下临界值（近似）")
    print("  ".join(f"{500 / r.screenshot:.2%}" for r in OBSERVED))
    print("p 和 Δ 均未知。没有无条件的提速下限，后移不消除总耗时，也不保证状态一致。")
    print("验证时须分别记录同一设备时钟下的采集间隔、编码时长和主机端总耗时。")


if __name__ == "__main__":
    main()
