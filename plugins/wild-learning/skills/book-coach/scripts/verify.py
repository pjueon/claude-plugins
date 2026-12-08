"""후처리한 장 파일이 raw 와 어긋나지 않았는지 기계적으로 확인한다.

사용: python verify.py <book_dir>      (book_dir 에 raw/, manifest.json, NN-*.md 가 있어야 한다)
확인: 쪽 주석 집합 일치 · 각주 참조=정의=manifest 수 · 그림 링크와 설명 callout · 표 열 수 · 본문 글자 수 비율(0.9~1.15) · INDEX.md 의 장 링크
"""
import json
import re
import sys
from pathlib import Path

PAGE = re.compile(r"<!-- p\.(\d+) -->")


def body_chars(text):
    """그림 설명 callout·표·주석·마크다운 기호를 뺀 글자 수."""
    keep = []
    in_fig = False
    for line in text.splitlines():
        if line.startswith("> [!figure]"):
            in_fig = True
            continue
        if in_fig and line.startswith(">"):
            continue
        in_fig = False
        if line.lstrip().startswith("|") or line.startswith("![") or line.startswith("---") or line.startswith("[^"):
            continue
        keep.append(line)
    t = re.sub(r"<!--.*?-->", "", "\n".join(keep), flags=re.S)
    t = re.sub(r"\[\^\d+\]|<sup>|</sup>|[#>*_`●\s]", "", t)
    return len(t)


def raw_chars(text):
    t = re.sub(r"<!-- FOOTNOTES.*?(?=<!-- p\.|\Z)", "", text, flags=re.S)  # 각주 정의는 final 에서도 [^ 줄로 빠진다
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    return len(re.sub(r"<sup>|</sup>|[#>*_`●\s]", "", t))


def check(book):
    book = Path(book)
    man = json.loads((book / "manifest.json").read_text(encoding="utf-8"))
    ok = True
    for ch in man["chapters"]:
        raw = (book / "raw" / ch["file"]).read_text(encoding="utf-8")
        finals = list(book.glob(ch["file"][:2] + "-*.md"))
        if len(finals) != 1:
            print(f"[FAIL] {ch['file']}: 후처리 파일이 {len(finals)}개")
            ok = False
            continue
        fin = finals[0].read_text(encoding="utf-8")
        errs = []
        if set(PAGE.findall(raw)) != set(PAGE.findall(fin)):
            errs.append(f"쪽 주석 불일치 {sorted(set(PAGE.findall(raw)) ^ set(PAGE.findall(fin)), key=int)}")
        refs = set(re.findall(r"\[\^(\d+)\](?!:)", fin))
        defs = set(re.findall(r"^\[\^(\d+)\]:", fin, flags=re.M))
        if refs != defs or len(defs) != ch["footnotes"]:
            errs.append(f"각주 참조 {len(refs)} / 정의 {len(defs)} / manifest {ch['footnotes']}")
        for f in ch["figures"]:
            link = f"attachments/{f['file']}"
            if link not in fin:
                errs.append(f"그림 링크 없음 {f['file']}")
            elif not any(l.startswith("> [!figure]") for l in fin.split(link, 1)[1].splitlines()[:6]):
                errs.append(f"그림 설명 없음 {f['file']}")
        for tbl in re.findall(r"(?:^\|.*\|\s*$\n?)+", fin, flags=re.M):
            cols = {r.strip().count("|") for r in tbl.strip().splitlines()}
            if len(cols) != 1:
                errs.append(f"표 열 수 불일치 {sorted(cols)}")
        ratio = body_chars(fin) / max(raw_chars(raw), 1)
        if not 0.9 <= ratio <= 1.15:
            errs.append(f"본문 글자 수 비율 {ratio:.2f}")
        print(("[FAIL] " if errs else "[ OK ] ") + finals[0].name + (f" (비율 {ratio:.2f})" if not errs else ": " + "; ".join(errs)))
        ok = ok and not errs
    index = book / "INDEX.md"
    missing = [c["file"][:2] for c in man["chapters"]
               if not index.exists() or f"[[{c['file'][:2]}-" not in index.read_text(encoding="utf-8")]
    print(("[FAIL] INDEX.md: 링크 없는 장 " + ", ".join(missing)) if missing else "[ OK ] INDEX.md")
    return ok and not missing


if __name__ == "__main__":
    sys.exit(0 if check(sys.argv[1]) else 1)
