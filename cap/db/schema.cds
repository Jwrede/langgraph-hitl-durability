namespace desk;

using { cuid, managed } from '@sap/cds/common';

// Master and transaction data of a fictitious wholesaler (all data synthetic).
entity Customers {
  key ID              : String(10);
      name            : String(100);
      city            : String(60);
      deliveryAddress : String(200);
}

// Mail addresses that are registered contacts of a customer.
entity Contacts {
  key email    : String(120);
      customer : Association to Customers;
}

entity Products {
  key ID          : String(20);
      name        : String(120);
      description : String(500);
      unit        : String(10);
      listPrice   : Decimal(10, 2); // EUR per unit
      stock       : Integer;
}

entity Orders : managed {
  key ID            : String(12);
      customer      : Association to Customers;
      reference     : String(40);  // the customer's purchase order number, may be empty
      status        : String(10) default 'Open';
      netAmount     : Decimal(12, 2);
      approvedBy    : String(60);  // reviewer who released the order (orders above the approval limit)
      sourceMessage : String(120); // Message-ID of the mail the order came from
      items         : Composition of many OrderItems on items.order = $self;
}

entity OrderItems {
  key order     : Association to Orders;
  key pos       : Integer;
      product   : Association to Products;
      quantity  : Integer;
      unitPrice : Decimal(10, 2);
      netAmount : Decimal(12, 2);
}

// Messages the desk sends: approval requests to the reviewers' queue and replies to customers.
// A mail gateway (not part of this sample) delivers them; every row is one message a person receives.
entity Messages : cuid, managed {
  kind          : String(20); // approval_request | customer_reply
  recipient     : String(200);
  subject       : String(200);
  body          : String(5000);
  sourceMessage : String(120);
}

// Idempotency keys of write requests, stored in the same transaction as the write.
entity IdempotencyKeys {
  key ID          : String(200);
      operation   : String(60);
      requestHash : String(64);
      response    : LargeString;
      createdAt   : Timestamp;
}
