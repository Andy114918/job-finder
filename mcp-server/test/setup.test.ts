import { describe, expect, it } from "vitest";
// @ts-expect-error plain ESM script without types
import { checkClientId, checkClientSecret, cleanSubdomain, readVar, setVar, validGithubLogin, validSubdomain } from "../scripts/setup.mjs";
import { readFileSync } from "node:fs";

describe("setup script checks", () => {
	it("cleans subdomain input", () => {
		expect(cleanSubdomain("anirudh1-edupuganti")).toBe("anirudh1-edupuganti");
		expect(cleanSubdomain("Anirudh1-Edupuganti.workers.dev")).toBe("anirudh1-edupuganti");
		expect(cleanSubdomain("https://job-finder-mcp.anirudh1-edupuganti.workers.dev/mcp")).toBe("anirudh1-edupuganti");
		expect(validSubdomain("anirudh1-edupuganti")).toBe(true);
		expect(validSubdomain("bad sub")).toBe(false);
	});
	it("catches the client id / secret mix-up", () => {
		const id = "Ov23litcmkn2vAfvR7U6";
		const secret = "0123456789abcdef0123456789abcdef01234567";
		expect(checkClientId(id)).toBeNull();
		expect(checkClientId(secret)).toMatch(/SECRET/);
		expect(checkClientSecret(secret, id)).toBeNull();
		expect(checkClientSecret(id, id)).toMatch(/Client ID again/);
		expect(checkClientSecret("not-a-secret", id)).toMatch(/40 characters/);
		expect(validGithubLogin("Andy114918")).toBe(true);
		expect(validGithubLogin("-bad")).toBe(false);
	});
	it("edits wrangler.jsonc vars without touching comments", () => {
		const text = readFileSync(new URL("../wrangler.jsonc", import.meta.url), "utf-8");
		const out = setVar(setVar(text, "OWNER_GITHUB_LOGIN", "someone"), "MCP_RESOURCE", "https://w.x.workers.dev/mcp");
		expect(readVar(out, "OWNER_GITHUB_LOGIN")).toBe("someone");
		expect(readVar(out, "MCP_RESOURCE")).toBe("https://w.x.workers.dev/mcp");
		expect(out.split("\n").filter((l) => l.trim().startsWith("//")).length).toBe(text.split("\n").filter((l) => l.trim().startsWith("//")).length);
	});
});
