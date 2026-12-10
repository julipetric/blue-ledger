import { test } from 'node:test';
import assert from 'node:assert/strict';
import { accountParts, describeAccount, brokersOf, brokerPrefix } from '../src/lib/accountLabel.js';

test('accountParts reads the account shapes of a book', () => {
	assert.deepEqual(accountParts('Assets:Broker:Alpha:WRLD'), { kind: 'holding', broker: 'Alpha', instrument: 'WRLD', currency: null });
	assert.deepEqual(accountParts('Assets:Broker:Beta:Cash:EUR'), { kind: 'cash', broker: 'Beta', instrument: null, currency: 'EUR' });
	assert.deepEqual(accountParts('Assets:Broker:Gamma:FixedTerm:USD'), { kind: 'termDeposit', broker: 'Gamma', instrument: null, currency: 'USD' });
	assert.equal(accountParts('Equity:Funding:Alpha').kind, 'funding');
	assert.equal(accountParts('Equity:Funding:Alpha').broker, 'Alpha');
	assert.equal(accountParts('Income:Capital-Gains').kind, 'gains');
	assert.equal(accountParts('Income:Dividends').kind, 'dividends');
	assert.equal(accountParts('Income:Dividends:WRLD').kind, 'dividends');
	assert.equal(accountParts('Income:Contributions').kind, 'contributions');
	assert.equal(accountParts('Income:Yield').kind, 'yield');
	assert.equal(accountParts('Expenses:Commissions').kind, 'fees');
	assert.equal(accountParts('Expenses:Taxes:Withholding').kind, 'expense');
});

test('accountParts: unknown shapes have no broker, instrument or currency', () => {
	assert.deepEqual(accountParts('Liabilities:Loan'), { kind: 'other', broker: null, instrument: null, currency: null });
	assert.equal(accountParts('').kind, 'other');
	assert.equal(accountParts(undefined).kind, 'other');
	assert.equal(accountParts('Assets:Broker:Alpha').kind, 'other');
	assert.equal(accountParts('Assets:Broker:Alpha').broker, 'Alpha');
});

test('describeAccount gives a key and the parameters it needs', () => {
	assert.deepEqual(describeAccount('Assets:Broker:Alpha:WRLD'), { key: 'labels.holding', params: { broker: 'Alpha', instrument: 'WRLD' } });
	assert.deepEqual(describeAccount('Assets:Broker:Alpha:Cash:USD'), { key: 'labels.cash', params: { broker: 'Alpha', currency: 'USD' } });
	assert.deepEqual(describeAccount('Assets:Broker:Gamma:FixedTerm:USD'), { key: 'labels.termDeposit', params: { broker: 'Gamma', currency: 'USD' } });
	assert.deepEqual(describeAccount('Equity:Funding:Beta'), { key: 'labels.funding', params: { broker: 'Beta' } });
	assert.deepEqual(describeAccount('Income:Capital-Gains'), { key: 'labels.gains', params: {} });
	assert.deepEqual(describeAccount('Income:Dividends:WRLD'), { key: 'labels.dividends', params: {} });
	assert.deepEqual(describeAccount('Expenses:Commissions'), { key: 'labels.fees', params: {} });
	assert.deepEqual(describeAccount('Expenses:Taxes:Withholding'), { key: 'labels.expense', params: { name: 'Taxes · Withholding' } });
});

test('describeAccount humanizes unknown paths from their last segments', () => {
	assert.deepEqual(describeAccount('Liabilities:Credit-Card:Main'), { key: 'labels.other', params: { name: 'Credit Card · Main' } });
	assert.deepEqual(describeAccount('Foo'), { key: 'labels.other', params: { name: 'Foo' } });
});

test('brokersOf lists each broker once, sorted, from asset and funding accounts', () => {
	const paths = ['Assets:Broker:Beta:GOVB', 'Assets:Broker:Alpha:WRLD', 'Assets:Broker:Alpha:Cash:USD', 'Equity:Funding:Zeta', 'Income:Dividends'];
	assert.deepEqual(brokersOf(paths), ['Alpha', 'Beta']);
	assert.equal(brokerPrefix('Alpha'), 'Assets:Broker:Alpha');
});
