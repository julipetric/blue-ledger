// The guest portfolio: a book and its settings document kept in this browser's IndexedDB.
// Guests have no account and no key; the data never leaves the device, so it is stored as
// plain values. Keys: `book` (beancount text) and `settings` (the settings document).

const DB_NAME = 'blue-ledger-guest';
const STORE = 'kv';

function openDb() {
	return new Promise((resolve, reject) => {
		const request = indexedDB.open(DB_NAME, 1);
		request.onupgradeneeded = () => request.result.createObjectStore(STORE);
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => reject(request.error ?? new Error('IndexedDB is not available'));
	});
}

async function run(mode, action) {
	const db = await openDb();
	try {
		return await new Promise((resolve, reject) => {
			const tx = db.transaction(STORE, mode);
			const request = action(tx.objectStore(STORE));
			tx.oncomplete = () => resolve(request?.result);
			tx.onerror = () => reject(tx.error);
			tx.onabort = () => reject(tx.error);
		});
	} finally {
		db.close();
	}
}

/** The stored value for `key`, or undefined. */
export function guestGet(key) {
	return run('readonly', (store) => store.get(key));
}

export function guestSet(key, value) {
	return run('readwrite', (store) => store.put(value, key));
}

/** Removes the whole guest portfolio. */
export function guestClear() {
	return run('readwrite', (store) => store.clear());
}
