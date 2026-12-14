export const taxInclusiveFixture = [
  { tool: 'Checked PO ledger', purpose: 'Check the invoice price against the purchase order.', result: 'PO-2062 shows one annual hosting subscription at ₹1,00,000.', evidence: ['EV-01'] },
  { tool: 'Recomputed tax', purpose: 'Test whether the printed total includes IGST.', result: '₹1,18,000 inclusive of 18% IGST reconciles to ₹1,00,000 taxable value.', evidence: ['EV-02'] },
  { tool: 'Conclusion', purpose: '', result: 'Tax-inclusive presentation. Approve with a request for a separate IGST line.', evidence: ['EV-01', 'EV-02'] },
];
