p = "G:/treasurydemo/frontend/src/features/reports/SpecialReports.tsx"
s = open(p, encoding="utf-8").read()
def sub(old, new):
    global s
    assert old in s, old[:50]
    s = s.replace(old, new, 1)
sub('import { toast } from "@/components/ui/Toast";\nimport { useCan } from "@/lib/store";', 'import { toast, useCan } from "@/lib/store";')
sub('const [picked, setPicked] = useState<string[]>([]);', 'const [picked, setPicked] = useState<Set<string>>(new Set());')
sub('{ ids: picked }', '{ ids: [...picked] }')
sub('''          { key: "pick", label: "", render: (r: any) => canExport ? <input type="checkbox" aria-label={`Select ${r.title}`} checked={picked.includes(r.id)} onClick={(e) => e.stopPropagation()} onChange={(e) => setPicked(e.target.checked ? [...picked, r.id] : picked.filter((x) => x !== r.id))} /> : null },\n''', '')
sub('''        toolbar={canExport && picked.length > 0 ? <button className="btn-secondary" disabled={zip.isPending} onClick={() => zip.mutate(undefined)}>Download {picked.length} as ZIP</button> : undefined}
      />''', '''        selectable={canExport} selected={picked} onSelect={setPicked}
      />
      {canExport && picked.size > 0 && <div><button className="btn-secondary" disabled={zip.isPending} onClick={() => zip.mutate(undefined)}>Download {picked.size} as ZIP</button></div>}''')
sub('rowKey={(_r: any, i: number) => String(i)} caption="CSV preview"', 'rowKey={(r: any) => r.join("|")} caption="CSV preview"')
open(p, "w", encoding="utf-8").write(s)
f = "G:/treasurydemo/frontend/src/features/backoffice/FileWorkflows.tsx"
t = open(f, encoding="utf-8").read()
old = 'return api.post(`/fileops/endpoints/${sel}/drop`, fd); }'
assert old in t
t = t.replace(old, 'return api.upload(`/fileops/endpoints/${sel}/drop`, fd); }', 1)
open(f, "w", encoding="utf-8").write(t)
