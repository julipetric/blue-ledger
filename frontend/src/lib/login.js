// When the sign-in page sends the person on to the app.

/**
 * Whether the sign-in page has nothing left to offer and should leave for the home page.
 *
 * A session that is signed in already has the app, so the page leaves, except when it is a
 * sandbox (its owner reached the page to create an account), when the session expired (the form
 * is how it is replaced), while a request of the page is in flight, and while the page shows an
 * error that the person has not yet read.
 * @param {{ready: boolean, signedIn: boolean, sandbox: boolean, expired: boolean, busy: boolean, error: boolean}} page
 */
export function leavesLogin({ ready, signedIn, sandbox, expired, busy, error }) {
	return ready && signedIn && !sandbox && !expired && !busy && !error;
}
