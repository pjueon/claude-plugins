"""《야생 학습》 PDF → 장별 원시 마크다운(raw) 추출. 책 본문은 이 파일에 들어 있지 않다.

사용: python extract.py <pdf> <out_dir>
결과: <out_dir>/raw/NN.md, <out_dir>/attachments/*.png, <out_dir>/manifest.json
raw 는 LLM 후처리(각주 번호 매기기·그림 설명·표 옮기기) 전 단계다. SKILL.md 의 '추출' 절 참고.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

import fitz  # pymupdf

FOOTER_Y = 560          # 이보다 아래는 쪽번호·장 제목·워터마크
BODY_SIZE = 10.6        # 본문 글꼴 크기
H1_MIN, H2_SIZE, H3_SIZE = 30, 14.0, 12.0
CHAPTER_NUM_MIN = 100   # 장 표지의 큰 숫자
FOOTNOTE_MAX = 8.2      # 각주 글꼴 크기 상한(본문보다 작다)


BODY_FONTS = ("SM3SSMyungJo", "AGaramondPro")


def rows_of(page):
    """같은 높이(세로로 겹치는)의 줄 조각을 한 줄로 합치고 x 순으로 정렬한다. 6pt 각주 기호가 따로 떨어진 경우를 잡는다."""
    lines = [l for b in page.get_text("dict")["blocks"] if b["type"] == 0 for l in b["lines"]]
    lines.sort(key=lambda l: l["bbox"][3])
    rows = []
    for l in lines:
        y0, y1 = l["bbox"][1], l["bbox"][3]
        for r in rows:
            if min(y1, r["bbox"][3]) - max(y0, r["bbox"][1]) > 0.5 * min(y1 - y0, r["bbox"][3] - r["bbox"][1])                     and max(l["bbox"][0], r["bbox"][0]) - min(l["bbox"][2], r["bbox"][2]) < 40:
                r["parts"].append(l)
                r["bbox"] = tuple(fitz.Rect(r["bbox"]) | fitz.Rect(l["bbox"]))
                break
        else:
            rows.append({"parts": [l], "bbox": l["bbox"]})
    out = []
    for r in rows:
        r["parts"].sort(key=lambda l: l["bbox"][0])
        spans = [s for l in r["parts"] for s in l["spans"]]
        main = max(r["parts"], key=lambda l: sum(len(s["text"]) for s in l["spans"]))
        out.append({"spans": spans, "bbox": (r["parts"][0]["bbox"][0], main["bbox"][1], r["bbox"][2], r["bbox"][3])})
    out.sort(key=lambda l: (round(l["bbox"][1]), l["bbox"][0]))
    return out


def text_of(line):
    return "".join(s["text"] for s in line["spans"]).replace("\x07", "").replace("\t", " ")


def first_span(line):
    """줄의 대표 글꼴: 가장 많은 글자를 차지하는 span (앞에 붙은 6pt 기호는 무시)."""
    sp = [s for s in line["spans"] if s["text"].strip()]
    return max(sp, key=lambda s: len(s["text"].strip())) if sp else None


def book_page_offset(doc):
    """바닥글 쪽번호로 (PDF 쪽 index → 책 쪽번호) 오프셋을 다수결로 구한다."""
    votes = Counter()
    for i, p in enumerate(doc):
        for b in p.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                m = re.search(r"(\d{1,3})\s*$", text_of(l))
                if l["bbox"][1] >= FOOTER_Y and l["bbox"][1] < 600 and m:
                    votes[int(m.group(1)) - i] += 1
    return votes.most_common(1)[0][0]


def chapter_groups(doc):
    """목차 1단계 항목을 11개 묶음으로: 머리말+프롤로그 / 1~9장 / 참고 자료."""
    top = [(t.strip(), pg - 1) for lv, t, pg in doc.get_toc() if lv == 1 and pg > 0]
    start = next(i for i, (t, _) in enumerate(top) if t.startswith("머리말"))
    top = top[start:]
    chap = [i for i, (t, _) in enumerate(top) if re.match(r"\d+장", t)]
    groups = [top[: chap[0]]] + [[top[i]] for i in chap] + [top[chap[-1] + 1:]]
    out = []
    for n, g in enumerate(groups):
        first = g[0][1]
        last = (groups[n + 1][0][1] - 1) if n + 1 < len(groups) else doc.page_count - 1
        out.append({"no": n, "titles": [t for t, _ in g], "starts": {pg: t for t, pg in g},
                    "pdf_first": first, "pdf_last": last})
    return out


def figure_rects(page):
    """그림·표 후보 영역: 이미지 + (가로 장식선·전면 채움을 뺀) 벡터 도형을 세로로 묶는다."""
    W, H = page.rect.width, page.rect.height
    rects = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] == 1:
            r = fitz.Rect(b["bbox"])
            if r.width < W * 0.95 or r.height < H * 0.95:
                rects.append(r)
    for g in page.get_drawings():
        r = g["rect"]
        if r.width >= W * 0.95 and r.height >= H * 0.95:
            continue
        if r.height < 2 or r.width < 2:      # 제목 밑줄·박스 테두리 같은 가는 선
            continue
        if r.y0 >= FOOTER_Y:
            continue
        rects.append(r)
    rects.sort(key=lambda r: r.y0)
    merged = []
    for r in rects:
        if merged and r.y0 <= merged[-1].y1 + 12:
            merged[-1] |= r
        else:
            merged.append(fitz.Rect(r))
    return [r for r in merged if r.height > 20]


def classify(line, fig_rects, in_footnotes):
    s = first_span(line)
    if s is None:
        return None
    y0 = line["bbox"][1]
    if y0 >= FOOTER_Y:
        return None
    size = round(s["size"], 1)
    txt = text_of(line)
    if size >= CHAPTER_NUM_MIN:
        return None
    if size >= H1_MIN:
        return "h1"
    lr = fitz.Rect(line["bbox"])
    if any((r + (-14, -14, 14, 14)).intersects(lr) for r in fig_rects) and not s["font"].startswith(BODY_FONTS):
        return "fig"
    if size <= FOOTNOTE_MAX and ("\x07" in "".join(sp["text"] for sp in line["spans"]) or in_footnotes):
        return "fn"
    if size == H2_SIZE:
        return "h2"
    if size == H3_SIZE:
        return "h3"
    return "body"


def render_line(line):
    """본문 줄 하나. 6pt 기호(●)는 각주 표시로 그대로 두고, 6pt 인용 키는 <sup> 로 감싼다."""
    parts = []
    for s in line["spans"]:
        t = s["text"].replace("\x07", "").replace("\t", " ")
        if round(s["size"], 1) <= 6.5 and t.strip() and "●" not in t:
            parts.append(f"<sup>{t.strip()}</sup>")
        else:
            parts.append(t)
    return "".join(parts)


def extract(pdf, out):
    doc = fitz.open(pdf)
    off = book_page_offset(doc)
    out = Path(out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    (out / "attachments").mkdir(exist_ok=True)
    manifest = {"page_offset": off, "chapters": []}

    for ch in chapter_groups(doc):
        md, figs, fn_count = [], [], 0
        prev = None  # 직전 본문 줄 {"x":..,"y":..,"text":..}
        for i in range(ch["pdf_first"], ch["pdf_last"] + 1):
            page = doc[i]
            bp = i + off
            if i in ch["starts"]:
                md.append(f"\n# {ch['starts'][i]}\n")
                prev = None
            rects = figure_rects(page)
            page_comment = f"<!-- p.{bp} -->"
            lines = rows_of(page)
            body_x = [l["bbox"][0] for l in lines
                      if (s := first_span(l)) and round(s["size"], 1) == BODY_SIZE and l["bbox"][1] < FOOTER_Y]
            left = min(body_x) if body_x else 0
            page_started = False
            in_fn, fn_lines, fig_text = False, [], []
            for l in lines:
                kind = classify(l, rects, in_fn)
                if kind is None or kind == "h1":
                    continue
                txt = render_line(l)
                if kind == "fig":
                    fig_text.append(txt.strip())
                    lr = fitz.Rect(l["bbox"])
                    for k, r in enumerate(rects):  # 그림 밖으로 삐져나온 라벨·캡션까지 잘라 넣는다
                        if (r + (-14, -14, 14, 14)).intersects(lr):
                            rects[k] = r | lr
                    continue
                if kind == "fn":
                    if "\x07" in "".join(sp["text"] for sp in l["spans"]):
                        fn_count += 1
                        fn_lines.append("\n" + txt.strip())
                    else:
                        fn_lines.append(txt)
                    in_fn = True
                    continue
                stripped = txt.strip()
                if not stripped:
                    continue
                x, y = l["bbox"][0], l["bbox"][1]
                new_par = (
                    kind in ("h2", "h3") or prev is None or prev.get("kind") in ("h2", "h3")
                    or stripped.startswith(">") or prev["text"].lstrip().startswith(">")
                    or re.match(r"^(\d+\.|●|\*)\s", stripped)
                    or (x > left + 4 and abs(x - prev["x"]) > 3)
                    or (page_started and y - prev["y"] > 30)
                )
                if not page_started:
                    md.append(("\n\n" if new_par else "") + page_comment + ("\n" if new_par else ""))
                    page_started = True
                elif new_par:
                    md.append("\n\n")
                if kind == "h2":
                    md.append(f"## {stripped}\n")
                elif kind == "h3":
                    md.append(f"### {stripped}\n")
                else:
                    if not new_par and prev is not None and prev["text"].endswith(" "):
                        md.append(" ")
                    md.append(txt.strip())  # 줄 끝 공백(단어 경계)은 다음 줄을 붙일 때 prev 로 판단
                prev = {"x": x, "y": y, "text": txt, "kind": kind}
            if not page_started:
                md.append(f"\n\n{page_comment}\n")
            for k, r in enumerate(rects, 1):
                name = f"p{bp:03d}-fig{k}.png"
                page.get_pixmap(dpi=200, clip=r + (-14, -14, 14, 14)).save(out / "attachments" / name)
                figs.append({"page": bp, "file": name})
                md.append(f"\n\n<!-- FIGURE {name} -->\n")
            if fig_text:
                md.append("<!-- FIGURE-TEXT: " + " | ".join(fig_text).replace("--", "—") + " -->\n")
            if fn_lines:
                md.append("\n<!-- FOOTNOTES p.%d -->\n%s\n" % (bp, "".join(fn_lines).strip()))
        text = re.sub(r"\n{3,}", "\n\n", "".join(md)).strip() + "\n"
        name = f"{ch['no']:02d}.md"
        (out / "raw" / name).write_text(text, encoding="utf-8")
        manifest["chapters"].append({
            "file": name, "titles": ch["titles"],
            "pages": [ch["pdf_first"] + off, ch["pdf_last"] + off],
            "chars": len(re.sub(r"\s|<!--.*?-->", "", text, flags=re.S)),
            "footnotes": fn_count, "figures": figs,
        })
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    m = extract(sys.argv[1], sys.argv[2])
    for c in m["chapters"]:
        print(c["file"], c["titles"], c["pages"], "chars", c["chars"], "fn", c["footnotes"], "fig", len(c["figures"]))
