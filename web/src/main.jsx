import { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { approvedCsv, demoApi } from './demo.js'
import './style.css'

const DEMO = !!import.meta.env.VITE_DEMO // the online demo has no server

const TABS = [
  ['needs_review', 'Needs review'],
  ['ready', 'Ready'],
  ['approved', 'Approved'],
  ['rejected', 'Rejected'],
]
const LABEL = Object.fromEntries(TABS)
const EMPTY = {
  needs_review: 'Nothing is waiting for you. Invoices whose numbers do not add up appear here.',
  ready: 'No checked invoices are waiting for approval. Run the bot to fetch new ones.',
  approved: 'Nothing approved yet. Approved invoices go into the CSV export.',
  rejected: 'No rejected invoices.',
}
const FIELDS = [
  ['vendor_name', 'Vendor'],
  ['vendor_tax_id', 'Vendor tax ID'],
  ['invoice_no', 'Invoice number'],
  ['issue_date', 'Issue date', 'date'],
  ['currency', 'Currency'],
]
const BLANK_LINE = { description: '', quantity: '', unit_price: '', amount: '' }
const BLANK = { vendor_name: '', vendor_tax_id: '', invoice_no: '', issue_date: '', currency: '', lines: [BLANK_LINE], subtotal: '', tax: '', total: '' }

// version: the row version this person saw. The API refuses a change to anything newer.
async function serverApi(path, method = 'GET', { version, body } = {}) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: { ...(body && { 'content-type': 'application/json' }), ...(version && { 'if-match': version }) },
    body: body && JSON.stringify(body),
  }).catch(() => { throw new Error('The API is not reachable. Check that it is running.') })
  const data = await response.json().catch(() => ({}))
  if (response.ok) return data
  const { detail } = data
  if (Array.isArray(detail)) {
    throw new Error(detail.map(d => `${d.loc.slice(1).map(p => (typeof p === 'number' ? p + 1 : p)).join(' ').replaceAll('_', ' ')}: ${d.msg}`).join('. '))
  }
  throw new Error(detail || `The API answered with status ${response.status}`)
}

const api = DEMO ? demoApi(() => fetch('demo/invoices.json').then(r => r.json())) : serverApi
const fileUrl = (id, page) => (DEMO ? `demo/${id}${page ? `-${page}.png` : '.pdf'}` : `/api/invoices/${id}/${page ? `pages/${page}.png` : 'pdf'}`)

async function downloadCsv(e) {
  if (!DEMO) return
  e.preventDefault()
  const url = URL.createObjectURL(new Blob([await approvedCsv(api)], { type: 'text/csv' }))
  Object.assign(document.createElement('a'), { href: url, download: 'invoices-approved.csv' }).click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const money = value => (value == null ? '' : Number(value).toLocaleString('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 }))

function App() {
  const [invoices, setInvoices] = useState(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('needs_review')
  const [id, setId] = useState(() => Number(location.hash.slice(1)) || null)
  const [reviewer, setReviewer] = useState(() => localStorage.getItem('reviewer') || '')

  const refresh = useCallback(() => api('/invoices').then(rows => { setInvoices(rows); setError('') }, e => setError(e.message)), [])
  useEffect(() => {
    refresh()
    const timer = setInterval(refresh, 4000)
    const onHash = () => setId(Number(location.hash.slice(1)) || null)
    addEventListener('hashchange', onHash)
    return () => { clearInterval(timer); removeEventListener('hashchange', onHash) }
  }, [refresh])
  useEffect(() => localStorage.setItem('reviewer', reviewer), [reviewer])

  const shown = (invoices || []).filter(i => i.status === tab)
  const open = next => { location.hash = next || '' }

  // After a decision, move on to the next invoice of the same tab.
  const decided = () => {
    const at = shown.findIndex(i => i.id === id)
    open((shown[at + 1] || shown[at - 1])?.id)
    refresh()
  }

  return (
    <div className={id ? 'app has-open' : 'app'}>
      <header>
        <h1>Invoice review</h1>
        <p className="demo">Personal demo, fictitious data{DEMO && <>. Changes stay in this tab. <a href="demo/bot.mp4">Watch the bot run</a> · <a href="https://github.com/TonDungx/invoice-bot">Source code</a></>}</p>
        <label className="reviewer">Reviewer <input id="reviewer" value={reviewer} maxLength={80} placeholder="Your name" onChange={e => setReviewer(e.target.value)} /></label>
        <a className="button" href="/api/export.csv?status=approved" onClick={downloadCsv}>Export approved CSV</a>
      </header>
      <section className="queue" aria-label="Invoices">
        <nav>
          {TABS.map(([key, label]) => (
            <button key={key} aria-pressed={tab === key} onClick={() => setTab(key)}>
              {label} <b>{(invoices || []).filter(i => i.status === key).length}</b>
            </button>
          ))}
        </nav>
        {error && <p className="alert" role="alert">{error}</p>}
        {!invoices && !error && <p className="hint">Loading invoices…</p>}
        {invoices && !shown.length && <p className="hint">{EMPTY[tab]}</p>}
        <ul>
          {shown.map(i => (
            <li key={i.id}>
              <a href={`#${i.id}`} aria-current={i.id === id || undefined}>
                <span className="vendor">{i.vendor_name || 'Unreadable document'}</span>
                <span className="sum">{money(i.total)} {i.currency}</span>
                <span className="meta">{i.invoice_no} {i.issue_date && `· ${i.issue_date}`}</span>
                {i.reasons.length > 0 && <span className="why">{i.reasons.join('; ')}</span>}
              </a>
            </li>
          ))}
        </ul>
      </section>
      {id
        ? <Detail key={id} id={id} latest={invoices?.find(i => i.id === id)?.version} reviewer={reviewer} onChange={refresh} onDecided={decided} />
        : <main className="nothing"><p>Choose an invoice to compare the document with the extracted data.</p></main>}
    </div>
  )
}

function Detail({ id, latest, reviewer, onChange, onDecided }) {
  const [invoice, setInvoice] = useState(null)
  const [data, setData] = useState(BLANK)
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const alertRef = useRef(null)

  const load = useCallback(() => api(`/invoices/${id}`).then(row => {
    setInvoice(row)
    setData({ ...BLANK, ...row.data })
    setDirty(false)
  }), [id])
  useEffect(() => { load().catch(e => setError(e.message)) }, [load])
  useEffect(() => { if (error) alertRef.current?.scrollIntoView({ block: 'nearest' }) }, [error])

  const edit = change => { setData(d => ({ ...d, ...change })); setDirty(true) }
  const editLine = (n, change) => edit({ lines: data.lines.map((line, i) => (i === n ? { ...line, ...change } : line)) })
  const act = async work => {
    setBusy(true)
    setError('')
    try { await work() } catch (e) { setError(e.message); await onChange() } finally { setBusy(false) }
  }
  const save = () => act(async () => { await api(`/invoices/${id}`, 'PUT', { version: invoice.version, body: data }); await load(); await onChange() })
  const approve = () => {
    if (!reviewer.trim()) {
      setError('Enter your name in the Reviewer field first. It is stored with the approval.')
      document.getElementById('reviewer').focus()
      return
    }
    act(async () => { await api(`/invoices/${id}/approve`, 'POST', { version: invoice.version, body: { approved_by: reviewer } }); onDecided() })
  }
  const reject = () => act(async () => { await api(`/invoices/${id}/reject`, 'POST', { version: invoice.version }); onDecided() })

  if (!invoice) return <main className="nothing">{error ? <p role="alert">{error} <a href="#">Back to the list</a></p> : <p>Loading invoice…</p>}</main>

  const { status, reasons } = invoice
  const locked = status === 'approved'
  // The list is refreshed every few seconds, so it shows when someone else changed this invoice.
  const stale = !busy && Number(latest) > Number(invoice.version)
  const badLines = new Set(reasons.map(r => Number(/^line (\d+):/.exec(r)?.[1])))
  const badSum = {
    subtotal: reasons.some(r => r.includes('subtotal')),
    tax: false,
    total: reasons.some(r => r.includes('total') && !r.includes('up to subtotal')),
  }

  return (
    <>
      <section className="paper" aria-label="Document">
        <div className="bar"><a className="back" href="#">Back to list</a><a href={fileUrl(id)} target="_blank" rel="noreferrer">Open PDF</a></div>
        {invoice.pages === 0 && <p className="hint">This PDF cannot be displayed.</p>}
        {Array.from({ length: invoice.pages }, (_, n) => <img key={n} src={fileUrl(id, n + 1)} alt={`Page ${n + 1} of the invoice PDF`} />)}
      </section>
      <main className="data">
        <div className="bar"><h2>{data.invoice_no || 'Unreadable document'}</h2><span className={`status ${status}`}>{LABEL[status]}</span></div>
        {stale && <div className="alert stale" role="alert"><p>Someone else changed this invoice. Your unsaved edits here will be lost when you load the new version.</p><button type="button" className="button" onClick={() => act(load)}>Load new version</button></div>}
        {reasons.length > 0 && <div className="alert"><strong>{locked ? 'Approved with these findings' : 'Why this needs a person'}</strong><ul>{reasons.map(r => <li key={r}>{r}</li>)}</ul></div>}
        <form onSubmit={e => { e.preventDefault(); save() }}>
          <fieldset disabled={locked || busy || stale}>
            <div className="fields">
              {FIELDS.map(([key, label, type]) => (
                <label key={key} className={key}>{label}<input type={type || 'text'} value={data[key]} onChange={e => edit({ [key]: e.target.value })} /></label>
              ))}
            </div>
            <table>
              <thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th><th><span className="sr">Remove</span></th></tr></thead>
              <tbody>
                {data.lines.map((line, n) => (
                  <tr key={n} className={badLines.has(n + 1) ? 'bad' : ''}>
                    {['description', 'quantity', 'unit_price', 'amount'].map(key => (
                      <td key={key} data-label={key.replace('_', ' ')}><input aria-label={`Line ${n + 1} ${key.replace('_', ' ')}`} inputMode={key === 'description' ? undefined : 'decimal'} value={line[key]} onChange={e => editLine(n, { [key]: e.target.value })} /></td>
                    ))}
                    <td>{!locked && <button type="button" className="remove" aria-label={`Remove line ${n + 1}`} onClick={() => edit({ lines: data.lines.filter((_, i) => i !== n) })}>×</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!locked && <button type="button" className="quiet" onClick={() => edit({ lines: [...data.lines, BLANK_LINE] })}>Add line</button>}
            <div className="sums">
              {['subtotal', 'tax', 'total'].map(key => (
                <label key={key} className={badSum[key] ? 'bad' : ''}>{key[0].toUpperCase() + key.slice(1)}<input inputMode="decimal" value={data[key]} onChange={e => edit({ [key]: e.target.value })} /></label>
              ))}
            </div>
          </fieldset>
          {error && <p className="alert" role="alert" ref={alertRef}>{error}</p>}
          <div className="actions">
            {locked && <p className="hint">Approved by {invoice.approved_by}. Reject it to undo.</p>}
            {dirty && <button className="button main" disabled={busy || stale}>Save and check again</button>}
            {!locked && !dirty && <button type="button" className="button main" disabled={busy || stale} onClick={approve}>{reasons.length ? 'Approve anyway' : 'Approve'}</button>}
            {status !== 'rejected' && <button type="button" className="button" disabled={busy || stale} onClick={reject}>Reject</button>}
          </div>
        </form>
      </main>
    </>
  )
}

createRoot(document.getElementById('root')).render(<App />)
