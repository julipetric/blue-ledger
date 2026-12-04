<script>
	// How the service treats a portfolio, in plain language. The statements here describe the
	// zero-knowledge design (docs/superpowers/specs/2026-12-04-zero-knowledge-design.md); keep
	// them in step with it.
</script>

<svelte:head>
	<title>Privacy | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Privacy</h1>
	<p>
		Blue Ledger is built so the people who run it cannot read your portfolio. This page says how, and where the
		limits are.
	</p>
</div>

<div class="prose">
	<section class="section" aria-labelledby="model-h">
		<h2 id="model-h">The model</h2>
		<p>
			When you create an account, your browser turns your email and password into two secrets with a deliberately slow
			function (Argon2id). One of them is sent to the sign-in service in place of your password. The other never
			leaves your browser: it protects a random key, and that key encrypts your portfolio (AES-256-GCM). Only the
			protected key and the encrypted portfolio are stored on the server.
		</p>
		<p>
			Every number you see is computed in your browser. The portfolio is decrypted there, a copy of the ledger engine
			(the same Python code the public demo uses, running as WebAssembly) works on it, and the result is drawn on the
			page. Nothing about it is sent back.
		</p>
		<p>
			Your password, the key that opens your portfolio and your decrypted portfolio exist only in your browser's
			memory. They are never written to local storage, and locking, signing out or closing the tab discards them.
		</p>
	</section>

	<section class="section" aria-labelledby="sees-h">
		<h2 id="sees-h">What the server sees</h2>
		<ul>
			<li>Your email address.</li>
			<li>When your account was created and when your encrypted data was last changed.</li>
			<li>How big your encrypted data is, and how often you read or write it.</li>
			<li>The IP addresses requests come from, as any web service sees them.</li>
		</ul>
	</section>

	<section class="section" aria-labelledby="cannot-h">
		<h2 id="cannot-h">What it cannot see</h2>
		<ul>
			<li>Your password, or any secret that could open your portfolio.</li>
			<li>Your holdings, transactions, goals, settings or any computed number.</li>
			<li>The content of your backups or of the file you export.</li>
		</ul>
		<p>
			This holds for the database, its backups and the server logs alike: nobody with access to them can read a
			portfolio, the operator included. Each encrypted item is also bound to your account and its purpose, so the
			server cannot swap one user's data for another's without the decryption failing.
		</p>
	</section>

	<section class="section" aria-labelledby="forgot-h">
		<h2 id="forgot-h">A forgotten password cannot be recovered</h2>
		<p>
			Because nobody else holds a key, nobody can reset your password and keep your data. If you forget it,
			"Forgot password" lets you set a new one, and deletes the encrypted portfolio so you start over. Keep your
			password somewhere safe, and keep an encrypted backup: it opens with the password it was made with and needs
			nothing from the server.
		</p>
	</section>

	<section class="section" aria-labelledby="guest-h">
		<h2 id="guest-h">Guests and the public demo</h2>
		<p>
			Without an account, "Try it without an account" keeps a portfolio in this browser only. Nothing is sent to the
			server, and clearing the site's data deletes it. The public demo uses fictional data and is served as it is.
		</p>
	</section>

	<section class="section" aria-labelledby="trust-h">
		<h2 id="trust-h">What you have to trust</h2>
		<p>
			A web app runs code that the site serves, so a compromised deployment could in principle serve code that steals
			your password. This is the trust model of any web-based password manager. To keep it narrow, the code is open
			source, the engine and its libraries are served from this site itself and pinned by hash (no third party serves
			code that sees your portfolio), and a strict content security policy limits where the page may load code from
			and send data to. You can also read the source and run it yourself.
		</p>
		<p>
			Features that need the plain portfolio on a server, such as fetching prices on your behalf or an assistant that
			reads your book, are not offered for accounts.
		</p>
	</section>

	<p><a href="/login">Back to sign in</a></p>
</div>

<style>
	.prose {
		max-width: 44rem;
	}

	.prose p + p {
		margin-top: var(--space-3);
	}

	.prose ul {
		padding-left: var(--space-5);
	}
</style>
