"""Chart reading on daily bars: market structure (higher highs/lows or lower highs/lows), the last break of structure,
unfilled fair value gaps, inverse gaps, and liquidity (equal highs/lows where stops cluster, and recent sweeps of them).

This is DESCRIPTION ONLY: it is shown in each trade's analysis and on the dashboard but does not change any signal, size or
leverage, because none of these rules passed the backtest on their own or improved the trend rule reliably (structure.py,
Dec 6 2026). rows are (date, high, low, close). Not financial advice.
"""
K = 3


def _swings(rows):
    hi, lo = [], []
    for p in range(K, len(rows) - K):  # a swing needs K closed bars on its right, so the latest K bars can't be one yet
        h, l = rows[p][1], rows[p][2]
        if all(h > rows[j][1] for j in range(p - K, p + K + 1) if j != p): hi.append((p, h))
        if all(l < rows[j][2] for j in range(p - K, p + K + 1) if j != p): lo.append((p, l))
    return hi, lo


def read(rows, atr, fmt):
    if len(rows) < 40 or not atr: return {}, ""
    rows = rows[-250:]
    price = rows[-1][3]
    hi, lo = _swings(rows)
    out, txt = {}, []
    if len(hi) >= 2 and len(lo) >= 2:
        hh, hl = hi[-1][1] > hi[-2][1], lo[-1][1] > lo[-2][1]
        lh, ll = hi[-1][1] < hi[-2][1], lo[-1][1] < lo[-2][1]
        out["structure"] = "bullish" if hh and hl else "bearish" if lh and ll else "mixed"
        txt.append("Structure: " + ("higher highs and higher lows (bullish)" if out["structure"] == "bullish" else
                                    "lower highs and lower lows (bearish)" if out["structure"] == "bearish" else
                                    f"mixed ({'higher' if hh else 'lower'} high, {'higher' if hl else 'lower'} low)") + ".")
    # last break of structure: walk forward, a close beyond the latest confirmed swing
    bos, khi, klo, hi_i, lo_i = None, None, None, 0, 0
    for i in range(len(rows)):
        while hi_i < len(hi) and hi[hi_i][0] + K <= i: khi = hi[hi_i][1]; hi_i += 1
        while lo_i < len(lo) and lo[lo_i][0] + K <= i: klo = lo[lo_i][1]; lo_i += 1
        c = rows[i][3]
        if khi is not None and c > khi and bos != "up": bos = "up"; bos_at = (rows[i][0], khi)
        elif klo is not None and c < klo and bos != "down": bos = "down"; bos_at = (rows[i][0], klo)
    if bos:
        out["last_bos"] = bos
        txt.append(f"Last break of structure: {'up through' if bos == 'up' else 'down through'} {fmt(bos_at[1], price)} on {bos_at[0]:%b %d}.")
    # fair value gaps still open, and gaps that price closed through (inverse)
    gaps, inv = [], []
    for i in range(2, len(rows)):
        if rows[i][2] > rows[i - 2][1] and rows[i][2] - rows[i - 2][1] > 0.1 * atr: gaps.append(["up", rows[i - 2][1], rows[i][2], i])
        if rows[i][1] < rows[i - 2][2] and rows[i - 2][2] - rows[i][1] > 0.1 * atr: gaps.append(["down", rows[i][1], rows[i - 2][2], i])
    open_g = []
    for d, bot, top, born in gaps:
        later = rows[born + 1:]
        if d == "up":
            if any(r[3] < bot for r in later): inv.append(("resistance", bot, top)); continue
            if any(r[2] <= bot for r in later): continue  # fully filled
        else:
            if any(r[3] > top for r in later): inv.append(("support", bot, top)); continue
            if any(r[1] >= top for r in later): continue
        open_g.append((d, bot, top))
    below = [g for g in open_g if g[2] < price]; above = [g for g in open_g if g[1] > price]
    if below:
        g = max(below, key=lambda g: g[2]); out["fvg_below"] = [g[1], g[2]]
        txt.append(f"Nearest open fair value gap below: {fmt(g[1], price)} to {fmt(g[2], price)} ({'bullish' if g[0] == 'up' else 'bearish'}).")
    if above:
        g = min(above, key=lambda g: g[1]); out["fvg_above"] = [g[1], g[2]]
        txt.append(f"Nearest open gap above: {fmt(g[1], price)} to {fmt(g[2], price)} ({'bullish' if g[0] == 'up' else 'bearish'}).")
    near_inv = [x for x in inv if abs((x[1] + x[2]) / 2 - price) < 3 * atr]
    if near_inv:
        x = min(near_inv, key=lambda x: abs((x[1] + x[2]) / 2 - price)); out["inverse_fvg"] = [x[0], x[1], x[2]]
        txt.append(f"Inverse gap acting as {x[0]}: {fmt(x[1], price)} to {fmt(x[2], price)}.")
    # liquidity: equal highs above / equal lows below (stop clusters), else the nearest swing extreme
    def pools(points, side):
        res = []
        for a in range(len(points)):
            for b in range(a + 1, len(points)):
                if abs(points[a][1] - points[b][1]) < 0.15 * atr: res.append((points[a][1] + points[b][1]) / 2)
        return [x for x in res if (x > price if side == "above" else x < price)]
    ph, pl = pools(hi[-12:], "above"), pools(lo[-12:], "below")
    sh = [h for _, h in hi[-12:] if h > price]; sl = [l for _, l in lo[-12:] if l < price]
    if ph: out["liquidity_above"] = min(ph); txt.append(f"Liquidity above: equal highs near {fmt(min(ph), price)}.")
    elif sh: out["liquidity_above"] = min(sh); txt.append(f"Liquidity above: stops likely past the swing high {fmt(min(sh), price)}.")
    if pl: out["liquidity_below"] = max(pl); txt.append(f"Liquidity below: equal lows near {fmt(max(pl), price)}.")
    elif sl: out["liquidity_below"] = max(sl); txt.append(f"Liquidity below: stops likely under the swing low {fmt(max(sl), price)}.")
    # a sweep in the last 3 bars: wick through a swing level, close back inside
    for r in rows[-3:]:
        for _, h in hi[-4:]:
            if r[1] > h and r[3] < h: out["sweep"] = "high"; txt.append(f"Swept the swing high {fmt(h, price)} on {r[0]:%b %d} and closed back below.")
        for _, l in lo[-4:]:
            if r[2] < l and r[3] > l: out["sweep"] = "low"; txt.append(f"Swept the swing low {fmt(l, price)} on {r[0]:%b %d} and closed back above.")
    return out, " ".join(dict.fromkeys(txt))
