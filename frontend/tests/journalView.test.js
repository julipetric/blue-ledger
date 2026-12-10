import { test } from 'node:test';
import assert from 'node:assert/strict';
import { sumDecimals, groupPostings, realizedKind } from '../src/lib/journalView.js';

const lot = (units, extra = {}) => ({
	account: 'Assets:Broker:Alpha:WRLD',
	units,
	currency: 'WRLD',
	cost: '92.42',
	cost_currency: 'USD',
	cost_date: '2023-06-05',
	price: '50.00',
	price_currency: 'USD',
	...extra
});

test('sumDecimals is exact', () => {
	assert.equal(sumDecimals(['0.1', '0.2']), '0.3');
	assert.equal(sumDecimals(['-1', '-9', '-9', '-9', '-2']), '-30');
	assert.equal(sumDecimals(['1.50', '-2']), '-0.50');
	assert.equal(sumDecimals(['-0.05', '0.02']), '-0.03');
	assert.equal(sumDecimals(['x', '1']), null);
	assert.equal(sumDecimals([]), null);
});

test('consecutive lots of one sale collapse into a single group', () => {
	const rows = groupPostings([lot('-1'), lot('-9'), lot('-9'), lot('-9'), lot('-2'), { account: 'Equity:Funding:Alpha', units: '1500.00', currency: 'USD' }]);
	assert.equal(rows.length, 2);
	assert.equal(rows[0].kind, 'group');
	assert.equal(rows[0].units, '-30');
	assert.equal(rows[0].count, 5);
	assert.equal(rows[0].lots.length, 5);
	assert.equal(rows[0].price, '50.00');
	assert.equal(rows[1].kind, 'single');
});

test('fractional lot quantities sum without drift', () => {
	const [row] = groupPostings([lot('-0.1'), lot('-0.2')]);
	assert.equal(row.units, '-0.3');
});

test('a lone posting is left untouched', () => {
	const p = lot('-3');
	const rows = groupPostings([p]);
	assert.deepEqual(rows, [{ kind: 'single', posting: p }]);
	assert.equal(rows[0].posting, p);
});

test('postings with different prices or cost currencies are not merged', () => {
	assert.equal(groupPostings([lot('-1'), lot('-1', { price: '51.00' })]).every((r) => r.kind === 'single'), true);
	assert.equal(groupPostings([lot('-1'), lot('-1', { cost_currency: 'EUR' })]).every((r) => r.kind === 'single'), true);
	assert.equal(groupPostings([lot('-1'), lot('-1', { account: 'Assets:Broker:Beta:WRLD' })]).every((r) => r.kind === 'single'), true);
});

test('postings without a cost are never merged, and only consecutive ones group', () => {
	const cash = { account: 'Assets:Broker:Alpha:Cash:USD', units: '1', currency: 'USD' };
	assert.equal(groupPostings([cash, cash]).length, 2);
	const rows = groupPostings([lot('-1'), cash, lot('-1')]);
	assert.equal(rows.length, 3);
});

test('realizedKind reads the beancount sign of capital gains', () => {
	const gains = (units) => ({ account: 'Income:Capital-Gains', units });
	assert.equal(realizedKind(gains('-120.50')), 'gain');
	assert.equal(realizedKind(gains('35.00')), 'loss');
	assert.equal(realizedKind(gains('0.00')), null);
	assert.equal(realizedKind(gains(null)), null);
	assert.equal(realizedKind({ account: 'Income:Capital-Gains:Alpha', units: '-1' }), 'gain');
	assert.equal(realizedKind({ account: 'Income:Dividends', units: '-1' }), null);
});
