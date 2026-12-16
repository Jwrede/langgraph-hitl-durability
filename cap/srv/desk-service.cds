using desk as db from '../db/schema';

// OData V4 service at /odata/v4/desk, used by the agent (technical user "agent").
@requires: 'authenticated-user'
service DeskService @(path: '/odata/v4/desk', impl: 'srv/desk-service.js') {
  @readonly entity Customers  as projection on db.Customers;
  @readonly entity Contacts   as projection on db.Contacts;
  @readonly entity Products   as projection on db.Products;

  @restrict: [{ grant: ['READ', 'CREATE'], to: 'ServiceAgent' }]
  entity Orders     as projection on db.Orders;
  @readonly entity OrderItems as projection on db.OrderItems;

  @restrict: [{ grant: ['READ', 'CREATE'], to: 'ServiceAgent' }]
  entity Messages   as projection on db.Messages;
}

// Read access to everything and a reset to the seed data, for the measurement harness.
@requires: 'Admin'
service AdminService @(path: '/odata/v4/admin', impl: 'srv/admin-service.js') {
  @readonly entity Orders          as projection on db.Orders;
  @readonly entity OrderItems      as projection on db.OrderItems;
  @readonly entity Messages        as projection on db.Messages;
  @readonly entity IdempotencyKeys as projection on db.IdempotencyKeys;
  action reset() returns Boolean;
}
