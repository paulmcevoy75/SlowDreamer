"""Select full measures (owner, 17 Dec 2026): a dragged selection is a whole number of measures long, counted from
the beat where the drag started, which need not be beat 1. Start on beat 2 and drag into beat 3, and it runs to beat 2
of the next measure, and so on. In another meter each step is that measure's own number of beats. No Qt here."""
import bisect


def bar_length(index, bar_starts, per_bar):
    """Beats in the measure holding beat ``index``: from its bar line to the next. Before the first bar line or after
    the last, the usual ``per_bar``."""
    k = bisect.bisect_right(bar_starts, index) - 1
    if k < 0 or k + 1 >= len(bar_starts):
        return max(1, int(round(per_bar or 4)))
    return max(1, bar_starts[k + 1] - bar_starts[k])


def full_measures(count, bar_starts, anchor, pointer, per_bar=4):
    """(first, last) beat indexes, the selection running from beat ``first``'s start to beat ``last``'s start.

    ``anchor`` is the beat the drag started on and ``pointer`` the beat the pointer is in (``count`` beats in all,
    ``bar_starts`` the sorted beat indexes that start a bar). Dragging forward, the start stays on the anchor and the
    end goes to the first measure boundary (counted from the anchor) past the pointer's beat; dragging back, the end
    stays at the anchor beat's end and the start goes back by whole measures past the pointer."""
    bar_starts = sorted(bar_starts)
    last_index = count - 1
    if pointer >= anchor:
        end = anchor
        while end <= pointer and end < last_index:
            end += bar_length(end, bar_starts, per_bar)
        return anchor, min(end, last_index)
    end = min(anchor + 1, last_index)
    start = end
    while start > pointer and start > 0:
        start -= bar_length(start - 1, bar_starts, per_bar)
    return max(0, start), end
