// Reset to the seed data.
const cds = require('@sap/cds')
const state = require('./state')

const ORDER = ['OrderItems', 'Orders', 'Messages', 'IdempotencyKeys', 'Contacts', 'Customers', 'Products']
let snapshot = null

async function take() {
  const db = cds.entities('desk')
  const s = {}
  for (const n of ORDER) s[n] = await SELECT.from(db[n])
  return s
}

module.exports = class AdminService extends cds.ApplicationService {
  init() {
    const db = cds.entities('desk')
    this.on('reset', async () => {
      if (!snapshot) snapshot = await take()
      for (const n of ORDER) await DELETE.from(db[n])
      for (const n of [...ORDER].reverse()) if (snapshot[n].length) await INSERT.into(db[n]).entries(snapshot[n])
      state.resetOrders()
      return true
    })
    return super.init()
  }
}

cds.on('served', async () => { snapshot = await take() })
