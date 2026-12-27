const assert = require('node:assert/strict');
const tone = require('./static/admin-status');
for (const [value, expected] of [
  ['Paid','success'], ['Unpaid','warning'], ['Not paid','warning'],
  ['Awaiting confirmation','warning'], ['Failed / not sent','danger'],
  ['Accepted for sending','info'], ['Available','success'], ['Unavailable','danger'],
  ['Public event · Closing Soon','warning'], ['Private event · Open','success'],
  ['Cancelled','danger'], ['Closed','neutral'], ['Not confirmed','neutral'],
  ['Booking needs something paid','neutral'], ['Valid','success'], ['Expired','danger'],
  ['Under Review','warning'], ['Partially paid','warning'], ['Checklist incomplete','warning']
]) assert.equal(tone(value), expected, value);
console.log('Admin status semantics passed.');
