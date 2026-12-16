// Process-wide order number counter.
let next = 9001
module.exports = {
  nextOrderID: () => `O-${next++}`,
  resetOrders: () => { next = 9001 },
}
