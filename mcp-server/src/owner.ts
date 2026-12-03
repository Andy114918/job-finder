/** Who may use this server: the GitHub login(s) in OWNER_GITHUB_LOGIN (comma-separated). */

export function ownerLogins(setting: string | undefined): Set<string> {
	return new Set(
		(setting ?? "")
			.split(",")
			.map((s) => s.trim().toLowerCase())
			.filter(Boolean),
	);
}

export function isAllowedLogin(setting: string | undefined, login: string | undefined): boolean {
	return !!login && ownerLogins(setting).has(login.toLowerCase());
}
