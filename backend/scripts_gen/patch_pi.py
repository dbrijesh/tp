p = "app/fileops/printimage.py"
s = open(p, encoding="utf-8").read()
s = s.replace("""    return [Page(i, p) for i, p in enumerate(pages, 1)]""", """    for p in pages:
        while p and not p[-1].strip():  # blank lines at the foot of a page carry no content
            p.pop()
    return [Page(i, p) for i, p in enumerate(pages, 1)]""", 1)
open(p, "w", encoding="utf-8").write(s)
