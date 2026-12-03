import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { cityKey, hamming, keyHash, makeKeys, normalizeCompany, normalizeTitle, normalizeUrl, simhash } from "../src/fingerprint";

type Case = { in: any; out: any };
const vectors: Record<string, Case[]> = JSON.parse(readFileSync(new URL("../../shared/fingerprint_vectors.json", import.meta.url), "utf-8"));

describe("fingerprints match the Python implementation", () => {
	it.each(vectors.normalize_title)("normalizeTitle(%j)", ({ in: input, out }: Case) => {
		expect(normalizeTitle(input)).toBe(out);
	});
	it.each(vectors.normalize_company)("normalizeCompany(%j)", ({ in: input, out }: Case) => {
		expect(normalizeCompany(input)).toBe(out);
	});
	it.each(vectors.city_key)("cityKey(%j)", ({ in: input, out }: Case) => {
		expect(cityKey(input)).toBe(out);
	});
	it.each(vectors.normalize_url)("normalizeUrl(%j)", ({ in: input, out }: Case) => {
		expect(normalizeUrl(input)).toBe(out);
	});
	it.each(vectors.simhash)("simhash(%#)", ({ in: input, out }: Case) => {
		expect(simhash(input)).toBe(out);
	});
	it.each(vectors.key_hash)("keyHash(%j)", ({ in: input, out }: Case) => {
		expect(keyHash(input)).toBe(out);
	});
	it.each(vectors.make_keys)("makeKeys(%#)", ({ in: input, out }: Case) => {
		expect(makeKeys(input)).toEqual(out);
	});
});

describe("hamming", () => {
	it("counts differing bits across both halves", () => {
		expect(hamming("0000000000000000", "0000000000000000")).toBe(0);
		expect(hamming("ffffffffffffffff", "0000000000000000")).toBe(64);
		expect(hamming("8000000000000001", "0000000000000000")).toBe(2);
		expect(hamming("", "0000000000000000")).toBe(64);
	});
});
