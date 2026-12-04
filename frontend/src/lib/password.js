// Password policy of sign-up, password change and recovery. The password is the only thing
// between a copy of the database and the portfolio (the server holds everything needed to test
// a guess offline), so the policy asks for length and refuses what a guesser tries first.

export const MIN_LENGTH = 12;
/** Passwords made of a single kind of character are refused below this length. */
export const MIXED_UNTIL = 16;

// Passwords that appear at the top of every leaked-password list and that satisfy the length
// rule; shorter ones never reach this check. Compared after lower-casing and with separators
// removed.
const COMMON = new Set([
	'password1234',
	'password12345',
	'password123456',
	'passwordpassword',
	'123456789012',
	'1234567890123',
	'12345678901234',
	'123456789abc',
	'111111111111',
	'000000000000',
	'qwertyuiop12',
	'qwertyuiopas',
	'qwertyuiopasdf',
	'qwertyuiop123',
	'qwerty123456',
	'qwertyqwerty',
	'asdfghjklqwe',
	'asdfghjkl123',
	'abcdefghijkl',
	'abcdefghijklmnop',
	'abc123abc123',
	'iloveyou1234',
	'iloveyouiloveyou',
	'letmein12345',
	'welcome12345',
	'administrator',
	'changeme1234',
	'trustno1trustno1',
	'monkey123456',
	'dragon123456',
	'football1234',
	'baseball1234',
	'princess1234',
	'sunshine1234',
	'superman1234',
	'masterkey1234',
	'blueledger123',
	'blueledger1234',
	'contrasena123',
	'contrasena1234',
	'micontrasena',
	'1q2w3e4r5t6y',
	'1qaz2wsx3edc',
	'zaq12wsxcde3',
	'passw0rd1234',
	'p@ssw0rd1234',
	'password!234',
	'thequickbrownfox'
]);

const normalise = (text) => text.toLowerCase().replace(/[\s\-_.]+/g, '');

function classes(password) {
	return [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/].filter((re) => re.test(password)).length;
}

/**
 * Checks a new password.
 * @param {string} password
 * @param {string} [email] the account's email; a password that is the email or its local part is refused
 * @returns {string | null} the reason to show, or null when the password is acceptable
 */
export function passwordProblem(password, email = '') {
	if (typeof password !== 'string' || password.length < MIN_LENGTH) {
		return `Use at least ${MIN_LENGTH} characters.`;
	}
	const flat = normalise(password);
	const address = email.trim().toLowerCase();
	const local = address.split('@')[0];
	if (address && (flat === normalise(address) || (local.length >= 4 && flat === normalise(local)))) {
		return 'The password cannot be your email address.';
	}
	if (COMMON.has(flat)) return 'That password is too common. Choose a longer, unique one.';
	if (new Set(flat).size <= 2) return 'That password is too repetitive. Choose a longer, unique one.';
	if (password.length < MIXED_UNTIL && classes(password) < 2) {
		return `Mix letters, digits or symbols, or use ${MIXED_UNTIL} characters or more.`;
	}
	return null;
}

/** A short hint to show next to the field. */
export const PASSWORD_HINT = `At least ${MIN_LENGTH} characters; a long, unique phrase is best.`;
