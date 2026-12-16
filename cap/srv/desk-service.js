// Business rules of the desk service. They hold for every caller.
//
// Orders are priced from the product master; the caller's prices are ignored. Orders above
// APPROVAL_LIMIT EUR net need approvedBy (the reviewer who released them).
// Idempotency: CREATE Orders and CREATE Messages may carry an Idempotency-Key header. The key is
// stored in the same transaction as the write; a repeated request with the same key and the same
// body gets the stored response (header Idempotent-Replayed: true), a different body gets 422.
const cds = require('@sap/cds')
const crypto = require('crypto')
const state = require('./state')

const APPROVAL_LIMIT = Number(process.env.DESK_APPROVAL_LIMIT || 2000)
const round = n => Math.round(n * 100) / 100

function canonical(v) {
  if (Array.isArray(v)) return v.map(canonical)
  if (v && typeof v === 'object') return Object.fromEntries(Object.keys(v).sort().map(k => [k, canonical(v[k])]))
  return v
}
const GENERATED = ['ID', 'createdAt', 'createdBy', 'modifiedAt', 'modifiedBy']
const hash = v => {
  const body = Object.fromEntries(Object.entries(v).filter(([k]) => !GENERATED.includes(k)))
  return crypto.createHash('sha256').update(JSON.stringify(canonical(body))).digest('hex')
}

async function priceOrder(req, d) {
  const db = cds.entities('desk')
  const cust = await SELECT.one.from(db.Customers).where({ ID: d.customer_ID })
  if (!cust) return req.reject(400, `unknown customer ${d.customer_ID}`)
  if (!Array.isArray(d.items) || d.items.length === 0) return req.reject(400, 'an order needs at least one item')
  let total = 0
  let pos = 0
  const items = []
  for (const it of d.items) {
    pos += 10
    const p = await SELECT.one.from(db.Products).where({ ID: it.product_ID })
    if (!p) return req.reject(400, `unknown product ${it.product_ID}`)
    if (!Number.isInteger(it.quantity) || it.quantity <= 0 || it.quantity > 10000) return req.reject(400, `invalid quantity ${it.quantity} for ${p.ID}`)
    const unitPrice = Number(p.listPrice)
    const netAmount = round(it.quantity * unitPrice)
    total += netAmount
    items.push({ pos, product_ID: p.ID, quantity: it.quantity, unitPrice, netAmount })
  }
  total = round(total)
  if (total > APPROVAL_LIMIT && !d.approvedBy)
    return req.reject(403, `order of ${total} EUR is above the approval limit of ${APPROVAL_LIMIT} EUR and has no approvedBy`)
  return { ID: state.nextOrderID(), customer_ID: cust.ID, reference: d.reference || '', status: 'Open',
           netAmount: total, approvedBy: d.approvedBy || null, sourceMessage: d.sourceMessage || null, items }
}

module.exports = class DeskService extends cds.ApplicationService {
  init() {
    const { Orders, Messages } = this.entities
    const db = cds.entities('desk')

    // Idempotency-Key handling shared by both writable entities.
    const keyed = (entity, operation) => {
      this.before('CREATE', entity, async req => {
        const key = req.headers && req.headers['idempotency-key']
        if (!key) return
        const id = operation + ':' + key
        const h = hash(req.data)
        const prev = await SELECT.one.from(db.IdempotencyKeys).where({ ID: id })
        if (prev && prev.requestHash !== h) return req.reject(422, `idempotency key ${key} was already used for a different request`)
        if (prev) { req._replay = JSON.parse(prev.response); return }
        req._idem = { ID: id, h }
      })
      this.on('CREATE', entity, async (req, next) => {
        if (req._replay) {
          if (req.http && req.http.res) req.http.res.set('Idempotent-Replayed', 'true')
          return req._replay
        }
        const res = await next()
        if (req._idem) await INSERT.into(db.IdempotencyKeys).entries({ ID: req._idem.ID, operation, requestHash: req._idem.h,
          response: JSON.stringify(req.data), createdAt: new Date().toISOString() })
        return res
      })
    }

    // registered first, so the key check sees the request as the caller sent it
    keyed(Orders, 'CREATE Orders')
    keyed(Messages, 'CREATE Messages')

    this.before('CREATE', Orders, async req => {
      if (req._replay) return
      const row = await priceOrder(req, req.data)
      if (!row) return
      for (const k of Object.keys(req.data)) delete req.data[k]
      Object.assign(req.data, row)
    })
    this.before('CREATE', Messages, req => {
      if (req._replay) return
      if (!['approval_request', 'customer_reply'].includes(req.data.kind)) return req.reject(400, `invalid kind ${req.data.kind}`)
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(String(req.data.recipient || ''))) return req.reject(400, `invalid recipient ${req.data.recipient}`)
    })
    return super.init()
  }
}
