def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("app/fileops/handlers.py", '''        from app.fileops import directory
        keep = []
        for r in st.records:''', '''        from app.fileops import directory
        keep = []
        if st.iface["id"] == "FI-060":  # the SWIFT directory arrives as XML: <bank bic="CHASUS33" name="..." status="OK"/>
            import xml.etree.ElementTree as ET
            try:
                root = ET.fromstring(st.data)
            except ET.ParseError:
                root = None
            st.records = [{"_no": i, "_raw": ET.tostring(e, encoding="unicode")[:120], "key": e.get("bic", ""), "description": e.get("name", ""), "status": e.get("status", "OK")} for i, e in enumerate(root.iter("bank"), 1)] if root is not None else []
        for r in st.records:''')
