"""選挙の前だけ増える国の契約：調達ポータルの落札実績を落札決定日で並べ、
国政選挙の投票日前90日間を、選挙のない年の同じ日付の期間と比べる。"""
import datetime as dt
from collections import defaultdict

from lib import oc, pportal

YEARS = 11
DAYS = 90
# 国政選挙の投票日（衆＝衆議院総選挙、参＝参議院通常選挙）。総務省・各選挙管理委員会の公表による。
ELECTIONS = [("衆", "2014-12-14"), ("参", "2016-07-10"), ("衆", "2017-10-22"), ("参", "2019-07-21"),
             ("衆", "2021-10-31"), ("参", "2022-07-10"), ("衆", "2024-10-27"), ("参", "2025-07-20"), ("衆", "2026-02-08")]
GROUP_NAME = {"A": "衆議院", "B": "参議院", "C": "国立国会図書館", "D": "最高裁判所", "E": "会計検査院", "F": "人事院", "G": "内閣官房",
              "H": "内閣法制局", "J": "内閣府・警察庁・金融庁など", "K": "総務省", "L": "法務省", "M": "外務省", "N": "財務省",
              "O": "文部科学省", "P": "厚生労働省", "Q": "農林水産省", "R": "経済産業省", "S": "国土交通省", "T": "環境省",
              "U": "防衛省", "V": "復興庁", "W": "デジタル庁", "X": "防災庁"}


def d(s):
    return dt.date.fromisoformat(s)


def shift(day, years):
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 2月29日
        return day.replace(year=day.year + years, day=28)


def run():
    df = pportal.load(YEARS)
    df["day"] = df["date"].dt.date
    df["grp"] = df["min"].str[0]
    lo, hi = df["day"].min(), df["day"].max()
    oc.log("期間", lo, hi, "件数", len(df))
    edays = [d(e) for _, e in ELECTIONS]
    by_day = df.groupby(["day", "grp"])["price"].agg(["sum", "count"])
    day_tot = df.groupby("day")["price"].agg(["sum", "count"])

    def _sum(start, end, grp):
        s = day_tot if grp is None else by_day.xs(grp, level="grp")
        s = s.loc[(s.index >= start) & (s.index < end)]
        return float(s["sum"].sum()), int(s["count"].sum())

    def window_sum(end, grp=None):
        """90日間の落札額・件数を、その前後1年（365日）の合計に占める割合として返す（年々の件数の増加を打ち消す）。"""
        start = end - dt.timedelta(days=DAYS)
        ys, ye = end - dt.timedelta(days=228), end + dt.timedelta(days=137)   # 90日を真ん中に含む365日
        if ys < lo or ye > hi + dt.timedelta(days=1):
            return None
        a, c = _sum(start, end, grp)
        ya, yc = _sum(ys, ye, grp)
        if ya <= 0 or yc <= 0:
            return None
        return a / ya, c / yc, a

    def quiet(end):
        """比較に使う期間が、それ自体『選挙の前90日』や選挙直後30日に重ならないこと。"""
        start = end - dt.timedelta(days=DAYS)
        return all(not (start - dt.timedelta(days=30) <= e <= end + dt.timedelta(days=DAYS)) for e in edays)

    grps = sorted(df["grp"].dropna().unique())
    erows, mrows = [], defaultdict(lambda: {"pre": 0.0, "base": 0.0, "n": 0})
    for kind, es in ELECTIONS:
        e = d(es)
        cur = window_sum(e)
        if cur is None:
            continue
        bases = [window_sum(shift(e, k)) for k in (-3, -2, -1, 1, 2, 3) if quiet(shift(e, k))]
        bases = [b for b in bases if b]
        if len(bases) < 2:
            continue
        bamt = sum(b[0] for b in bases) / len(bases)
        bcnt = sum(b[1] for b in bases) / len(bases)
        erows.append({"election": "%s %s" % ("衆議院選挙" if kind == "衆" else "参議院選挙", es), "pre": cur[0] * 100, "base": bamt * 100, "amt": cur[2] / 1e8,
                      "ratio": cur[0] / bamt if bamt else None, "cnt_ratio": cur[1] / bcnt if bcnt else None, "nbase": len(bases)})
        for g in grps:
            c = window_sum(e, g)
            bs = [window_sum(shift(e, k), g) for k in (-3, -2, -1, 1, 2, 3) if quiet(shift(e, k))]
            bs = [b for b in bs if b]
            if not c or len(bs) < 2:
                continue
            m = mrows[g]
            m["pre"] += c[0] * c[2]          # 金額で重み付け
            m["base"] += sum(b[0] for b in bs) / len(bs) * c[2]
            m["amt"] = m.get("amt", 0) + c[2]
            m["n"] += 1
            m.setdefault("per", []).append((es, c[0] / (sum(b[0] for b in bs) / len(bs)) if sum(b[0] for b in bs) else None))
    oc.check(len(erows) >= 4, "比較できた選挙が少なすぎます(%d)" % len(erows))
    ms = []
    for g, m in mrows.items():
        if m.get("amt", 0) < 5e9 or m["n"] < 3:   # 選挙前の落札が合計50億円未満の府省は除く（ぶれが大きい）   # 比較期間の平均が10億円未満の府省は除く（ぶれが大きい）
            continue
        ups = sum(1 for _, r in m["per"] if r and r > 1)
        ms.append({"ministry": GROUP_NAME.get(g, g), "ratio": m["pre"] / m["base"], "pre": m["pre"] / m["amt"] * 100, "base": m["base"] / m["amt"] * 100, "amt": m["amt"] / 1e8,
                   "up": "%d/%d回" % (ups, m["n"])})
    ms.sort(key=lambda r: -r["ratio"])
    erows.sort(key=lambda r: -(r["ratio"] or 0))
    per = "%s〜%s" % (lo.isoformat(), hi.isoformat())
    meth = ("調達ポータルの落札実績（%s）を落札決定日で数え、各国政選挙の投票日前%d日間の落札額を、"
            "前後3年の同じ日付の期間のうち、その期間が別の選挙の前90日・選挙後30日に重ならないものの%d日間の平均と比べました。年々の件数の増え方の違いを打ち消すため、どちらも『その90日を含む1年間の落札額に占める割合』で比べています。" % (per, DAYS, DAYS))
    meth_en = "Awards (p-portal, %s) in the %d days before each national election vs. the average of the same calendar window in years without an election." % (per, DAYS)
    src = [{"name": "落札実績オープンデータ", "org": "調達ポータル（デジタル庁）", "url": pportal.PAGE, "license": "政府標準利用規約（第2.0版）"}]
    R = [{"id": "election", "tab": "選挙ごと", "tab_en": "By election", "title": "選挙前90日の落札額は、ふだんの何倍か", "title_en": "Pre-election awards vs normal years",
          "desc": "1倍より大きいほど、選挙前に契約が多い。", "rows": erows, "method": meth, "method_en": meth_en, "share_label": "election", "share_value": "ratio",
          "columns": [{"key": "election", "label": "選挙", "label_en": "Election"},
                      {"key": "ratio", "label": "落札額の倍率", "label_en": "Amount ratio", "type": "num", "fmt": "2", "bar": True},
                      {"key": "cnt_ratio", "label": "件数の倍率", "label_en": "Count ratio", "type": "num", "fmt": "2"},
                      {"key": "pre", "label": "1年の落札に占める割合（選挙前90日, %）", "label_en": "Share of the year (pre-election, %)", "type": "num", "fmt": "1"},
                      {"key": "base", "label": "同じ時期・ふだんの年（%）", "label_en": "Same window, normal years (%)", "type": "num", "fmt": "1"},
                      {"key": "amt", "label": "選挙前90日の落札額（億円）", "label_en": "Pre-election awards (100M JPY)", "type": "num", "fmt": "1"}]},
         {"id": "ministry", "tab": "府省別", "tab_en": "By ministry", "title": "選挙前に契約が増える府省", "title_en": "Ministries whose awards rise before elections",
          "desc": "全選挙を通した倍率。『増えた回数』は選挙ごとに1倍を超えた回数。", "rows": ms, "method": meth, "method_en": meth_en,
          "share_label": "ministry", "share_value": "ratio",
          "columns": [{"key": "ministry", "label": "府省", "label_en": "Ministry"},
                      {"key": "ratio", "label": "落札額の倍率", "label_en": "Amount ratio", "type": "num", "fmt": "2", "bar": True},
                      {"key": "up", "label": "増えた回数", "label_en": "Times up"},
                      {"key": "pre", "label": "1年の落札に占める割合（選挙前, %）", "label_en": "Share of year, pre-election (%)", "type": "num", "fmt": "1"},
                      {"key": "base", "label": "同じ時期・ふだんの年（%）", "label_en": "Same window, normal years (%)", "type": "num", "fmt": "1"},
                      {"key": "amt", "label": "選挙前90日の落札額の合計（億円）", "label_en": "Pre-election awards (100M JPY)", "type": "num", "fmt": "1"}]}]
    allr = sum(r["pre"] * r["amt"] for r in erows) / sum(r["base"] * r["amt"] for r in erows)
    meta = {"data_period": per, "headline": "国政選挙の前90日の国の落札額は、ふだんの年の同じ時期の%.2f倍でした。" % allr,
            "headline_en": "In the 90 days before national elections, government awards were %.2fx the same period in normal years." % allr,
            "stats": [{"label": "比べた選挙", "label_en": "Elections", "value": len(erows), "unit": "回"},
                      {"label": "全選挙を通した倍率", "label_en": "Overall ratio", "value": allr, "fmt": "2", "unit": "倍"},
                      {"label": "読み込んだ落札", "label_en": "Awards read", "value": len(df), "unit": "件"}], "sources": src}
    search = [{"n": r["ministry"], "s": "倍率 %.2f" % r["ratio"], "k": [["増えた回数", r["up"]]]} for r in ms]
    oc.write(meta, R, search=search)


if __name__ == "__main__":
    oc.main(run)
