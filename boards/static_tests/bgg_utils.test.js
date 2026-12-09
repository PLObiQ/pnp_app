const test = require('node:test');
const assert = require('node:assert/strict');

const {
  hasValue,
  isHttpsUrl,
  isBggImageUrl,
  formatWeight,
  reservationThreshold,
} = require('../static/boards/bgg_utils.js');

test('hasValue rejects empty values but keeps zero and false', () => {
  assert.equal(hasValue(null), false);
  assert.equal(hasValue(undefined), false);
  assert.equal(hasValue(''), false);
  assert.equal(hasValue('   '), false);
  assert.equal(hasValue(0), true);
  assert.equal(hasValue(false), true);
  assert.equal(hasValue('x'), true);
});

test('isHttpsUrl accepts only parsable https URLs', () => {
  assert.equal(isHttpsUrl('https://boardgamegeek.com/boardgame/1/'), true);
  assert.equal(isHttpsUrl('https://user:pass@boardgamegeek.com/'), true);
  assert.equal(isHttpsUrl('http://boardgamegeek.com/'), false);
  assert.equal(isHttpsUrl('nie-url'), false);
});

test('isBggImageUrl accepts official https hosts', () => {
  assert.equal(isBggImageUrl('https://cf.geekdo-images.com/thumb.jpg'), true);
  assert.equal(isBggImageUrl('https://boardgamegeek.com/image.jpg'), true);
  assert.equal(isBggImageUrl('https://images.geekdo-images.com/image.jpg'), true);
});

test('isBggImageUrl rejects insecure, foreign and credentialed URLs', () => {
  assert.equal(isBggImageUrl('http://cf.geekdo-images.com/thumb.jpg'), false);
  assert.equal(isBggImageUrl('https://evil.example/thumb.jpg'), false);
  assert.equal(isBggImageUrl('https://user:pass@cf.geekdo-images.com/a.jpg'), false);
  assert.equal(isBggImageUrl('https://cf.geekdo-images.com.evil.example/a.jpg'), false);
  assert.equal(isBggImageUrl('nie-url'), false);
});

test('formatWeight normalizes numbers and keeps invalid input', () => {
  assert.equal(formatWeight(null), null);
  assert.equal(formatWeight('  '), null);
  assert.equal(formatWeight(2.5), '2.50');
  assert.equal(formatWeight('3'), '3.00');
  assert.equal(formatWeight('abc'), 'abc');
});

test('reservationThreshold caps best by max when max is valid', () => {
  assert.equal(reservationThreshold(5, '4'), 4);
  assert.equal(reservationThreshold(3, '4'), 3);
  assert.equal(reservationThreshold(3, '0'), 3);
  assert.equal(reservationThreshold(3, 'abc'), 3);
  assert.equal(reservationThreshold('abc', '4'), Number.NaN);
});
