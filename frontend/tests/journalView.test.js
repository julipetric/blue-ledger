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

import { describeTransaction } from '../src/lib/journalView.js';

const post = (account, units, currency, extra = {}) => ({ account, units, currency, ...extra });

test('describeTransaction: a buy settled on the funding account', () => {
	const d = describeTransaction([
		post('Assets:Broker:Alpha:WRLD', '10', 'WRLD', { cost: '107.08', cost_currency: 'USD' }),
		{ account: 'Equity:Funding:Alpha', units: null }
	]);
	assert.deepEqual(d, { kind: 'buy', params: { units: '10', instrument: 'WRLD', broker: 'Alpha' }, amount: '1070.80 USD', realized: null });
});

test('describeTransaction: a FIFO sale with its realized result', () => {
	const d = describeTransaction([
		post('Assets:Broker:Alpha:WRLD', '-3', 'WRLD', { cost: '100', cost_currency: 'USD', price: '109.01', price_currency: 'USD' }),
		post('Assets:Broker:Alpha:WRLD', '-1', 'WRLD', { cost: '110', cost_currency: 'USD', price: '109.01', price_currency: 'USD' }),
		post('Equity:Funding:Alpha', '436.04', 'USD'),
		post('Income:Capital-Gains', '-36.04', 'USD')
	]);
	assert.equal(d.kind, 'sell');
	assert.deepEqual(d.params, { units: '4', instrument: 'WRLD', broker: 'Alpha' });
	assert.equal(d.amount, '436.04 USD');
	assert.deepEqual(d.realized, { kind: 'gain', amount: '36.04 USD' });
});

test('describeTransaction: a fund subscription pays from cash', () => {
	const d = describeTransaction([
		post('Assets:Broker:Gamma:MMUSD', '5', 'MMUSD', { cost: '1', cost_currency: 'USD' }),
		post('Assets:Broker:Gamma:Cash:USD', '-5', 'USD')
	]);
	assert.equal(d.kind, 'subscription');
	assert.equal(d.amount, '5 USD');
});

test('describeTransaction: dividends, interest, contributions, withdrawals', () => {
	assert.equal(describeTransaction([post('Assets:Broker:Alpha:Cash:USD', '3.20', 'USD'), { account: 'Income:Dividends', units: null }]).kind, 'dividend');
	const interest = describeTransaction([post('Assets:Broker:Gamma:FixedTerm:USD', '0.67', 'USD'), { account: 'Income:Yield', units: null }]);
	assert.deepEqual([interest.kind, interest.amount], ['interest', '0.67 USD']);
	const c = describeTransaction([post('Equity:Funding:Alpha', '500.00', 'USD'), { account: 'Income:Contributions', units: null }]);
	assert.deepEqual([c.kind, c.amount, c.params.broker], ['contribution', '500.00 USD', 'Alpha']);
	assert.equal(describeTransaction([post('Equity:Funding:Alpha', '-500.00', 'USD'), { account: 'Income:Contributions', units: null }]).kind, 'withdrawal');
});

test('describeTransaction: currency exchange and money moved between a broker\'s accounts', () => {
	const fx = describeTransaction([post('Assets:Broker:Beta:Cash:USD', '-100', 'USD'), post('Assets:Broker:Beta:Cash:EUR', '90', 'EUR')]);
	assert.deepEqual([fx.kind, fx.amount], ['fx', '100 USD → 90 EUR']);
	const move = describeTransaction([post('Assets:Broker:Gamma:Cash:USD', '-200', 'USD'), post('Assets:Broker:Gamma:FixedTerm:USD', '200', 'USD')]);
	assert.deepEqual([move.kind, move.amount], ['transfer', '200 USD']);
});

test('describeTransaction: anything unrecognized is other', () => {
	assert.equal(describeTransaction([post('Liabilities:Loan', '-5', 'USD'), post('Assets:Broker:Alpha:Cash:USD', '5', 'USD')]).kind, 'other');
	assert.equal(describeTransaction([]).kind, 'other');
	assert.equal(describeTransaction([post('Assets:Broker:Alpha:WRLD', '1', 'WRLD'), post('Assets:Broker:Beta:Cash:USD', '-1', 'USD')]).kind, 'other');
});
