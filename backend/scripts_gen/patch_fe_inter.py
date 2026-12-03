p = "../frontend/src/features/payments/PaymentForm.tsx"
s = open(p, encoding="utf-8").read()
# state
anchor = "  const [quote, setQuote] = useState<any>(null);\n"
assert anchor in s
s = s.replace(anchor, anchor + '  const [useInter, setUseInter] = useState<boolean>(!!draft?.intermediary);\n  const [inter, setInter] = useState<any>(() => ({ bic: draft?.intermediary?.bic ?? "", aba: draft?.intermediary?.aba ?? "", name: draft?.intermediary?.name ?? "", account: draft?.intermediary?.account ?? "" }));\n', 1)
# body
old = "    if (quote) body.fx_quote_id = quote.id;\n"
assert old in s
s = s.replace(old, old + "    if (isWire) body.intermediary = useInter ? inter : {};\n", 1)
# isWire
old = '  const isIntl = sel.rail === "wire_intl";\n'
s = s.replace(old, old + '  const isWire = sel.rail === "wire_intl" || sel.rail === "wire_domestic";\n', 1)
# UI: after the charges block (isIntl) before customer reference
old = '          <div className="mt-3 grid gap-3 sm:grid-cols-2">\n            <TextField label="Customer reference"'
assert old in s
ui = '''          {isWire && (
            <div className="mt-3">
              <CheckField label="Send through an intermediary bank" checked={useInter} onChange={setUseInter} help="Only if the beneficiary's bank asked for one." />
              {useInter && (
                <fieldset className="mt-2 grid gap-3 rounded-lg border border-line p-3 sm:grid-cols-2"><legend className="px-1 text-xs font-semibold text-ink-muted">Intermediary bank</legend>
                  <TextField label="SWIFT / BIC" value={inter.bic} onChange={(e) => setInter({ ...inter, bic: e.target.value.toUpperCase() })} error={E("intermediary")} />
                  <TextField label="or ABA routing number" inputMode="numeric" maxLength={9} value={inter.aba} onChange={(e) => setInter({ ...inter, aba: e.target.value.replace(/\D/g, "") })} />
                  <TextField label="Bank name" value={inter.name} maxLength={35} onChange={(e) => setInter({ ...inter, name: e.target.value })} />
                  <TextField label="Your beneficiary's account at this bank" value={inter.account} maxLength={34} onChange={(e) => setInter({ ...inter, account: e.target.value })} />
                </fieldset>
              )}
            </div>
          )}
'''
s = s.replace(old, ui + old, 1)
# summary line
old = '            <div className="flex justify-between"><dt className="text-ink-muted">Value date</dt>'
s = s.replace(old, '            {isWire && useInter && (inter.bic || inter.aba) && <div className="flex justify-between"><dt className="text-ink-muted">Via</dt><dd>{inter.name || inter.bic || inter.aba}</dd></div>\n            }\n' + old, 1)
open(p, "w", encoding="utf-8").write(s)
