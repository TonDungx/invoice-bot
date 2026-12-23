// The review API for the online demo (VITE_DEMO=1): same answers as api/main.py, kept in this browser tab.
// There is no server, so visitors cannot see or break each other's changes.
const NUMBER = /^[+-]?(\d+\.?\d*|\.\d+)$/
const LINE = ['quantity', 'unit_price', 'amount']
const plain = text => String(text ?? '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
const today = () => new Date().toLocaleDateString('sv')

function invalid(inv) {
  const bad = (value, where) => {
    const digits = String(value).trim()
    if (!NUMBER.test(digits)) return `${where}: Input should be a valid decimal`
    if (Math.abs(digits) >= 1e12 || (digits.split('.')[1] || '').length > 10) return `${where}: number is out of range`
  }
  const day = new Date(`${inv.issue_date}T00:00:00Z`)
  return [
    (!/^\d{4}-\d\d-\d\d$/.test(inv.issue_date) || isNaN(day) || day.toISOString().slice(0, 10) !== inv.issue_date) && 'issue date: Input should be a valid date',
    ...inv.lines.flatMap((line, i) => LINE.map(key => bad(line[key], `lines ${i + 1} ${key.replace('_', ' ')}`))),
    ...['subtotal', 'tax', 'total'].map(key => bad(inv[key], key)),
  ].filter(Boolean)
}

/** The same checks, in the same order, as problems() in extract/validate.py. */
export function problems(inv, now = today()) {
  const differ = (a, b) => Math.abs(a - b) > 0.01 + 1e-6 // 1e-6: floats are not exact, the server uses decimals
  const year = Number(inv.issue_date.slice(0, 4))
  return [
    ...inv.lines.map((l, i) => differ(l.quantity * l.unit_price, l.amount) && `line ${i + 1}: quantity x price != amount`),
    differ(inv.lines.reduce((sum, l) => sum + Number(l.amount), 0), inv.subtotal) && 'lines do not add up to subtotal',
    differ(Number(inv.subtotal) + Number(inv.tax), inv.total) && 'subtotal + tax != total',
    inv.issue_date > now && 'issue date is in the future',
    year < Number(now.slice(0, 4)) - 10 && 'issue date is more than 10 years old',
    !inv.lines.length && 'no line items',
    Number(inv.total) === 0 && 'total is zero',
    ...['vendor_name', 'vendor_tax_id', 'invoice_no', 'currency'].map(key => !inv[key].trim() && `missing ${key}`),
  ].filter(Boolean)
}

/** rows: what `python -m samples.export_demo` wrote. Returns the same function as the real api(). */
export function demoApi(load) {
  let rows
  return async function api(path, method = 'GET', { version, body } = {}) {
    rows ||= await load()
    const [, , id, action] = path.split('/')
    if (!id) return rows.map(({ id, version, status, reasons, data }) => ({ id, version, status, reasons, ...data, lines: undefined }))
    const row = rows.find(r => r.id === Number(id))
    if (!row) throw new Error('Invoice not found')
    if (method === 'GET') return structuredClone(row)
    if (row.version !== version) throw new Error('This invoice changed after you opened it')
    let change
    if (method === 'PUT') {
      if (row.status === 'approved') throw new Error('Approved invoices cannot be edited')
      const errors = invalid(body)
      if (errors.length) throw new Error(errors.join('. '))
      const reasons = problems(body)
      if (body.vendor_tax_id.trim() === '99-0000001') reasons.push("vendor tax ID is our own tax ID, not the vendor's")
      const same = rows.filter(r => r !== row && r.status !== 'rejected' && plain(r.data.vendor_tax_id) === plain(body.vendor_tax_id) && plain(r.data.invoice_no) === plain(body.invoice_no))
      if (same.length) reasons.push(`same vendor and invoice number as record ${Math.min(...same.map(r => r.id))}`)
      change = { data: structuredClone(body), reasons, status: reasons.length ? 'needs_review' : 'ready' }
    } else if (action === 'approve') {
      const key = r => JSON.stringify([r.data.vendor_tax_id.trim(), r.data.invoice_no.trim()])
      if (!row.data.vendor_tax_id.trim() || !row.data.invoice_no.trim()) throw new Error('Vendor tax ID and invoice number are required')
      if (rows.some(r => r !== row && r.status === 'approved' && key(r) === key(row))) throw new Error("This vendor's invoice number is already approved")
      change = { status: 'approved', approved_by: body.approved_by.trim() }
    } else change = { status: 'rejected', approved_by: null }
    Object.assign(row, change, { version: String(Number(row.version) + 1) })
    return { status: row.status, reasons: row.reasons }
  }
}

/** The same file as csv_text() in api/store.py. */
export async function approvedCsv(api) {
  const names = ['id', 'vendor_name', 'vendor_tax_id', 'invoice_no', 'issue_date', 'currency', 'subtotal', 'tax', 'total', 'status', 'approved_by']
  const approved = (await api('/invoices')).filter(i => i.status === 'approved')
  const full = await Promise.all(approved.map(i => api(`/invoices/${i.id}`)))
  const cell = (name, value) => {
    let text = String(value ?? '')
    // Excel runs a cell that starts like this as a formula.
    if (['vendor_name', 'vendor_tax_id', 'invoice_no', 'currency', 'approved_by'].includes(name) && /^\s*[=+\-@]/.test(text)) text = `'${text}`
    return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text
  }
  return '\ufeff' + [names.join(','), ...full.map(r => names.map(n => cell(n, { ...r.data, ...r }[n])).join(','))].join('\r\n') + '\r\n'
}
