import { describe, expect, it } from "vitest";
import { fmtCompact, fmtMoney, fromUnits, isNegative, parseAmount, sumMoney, toUnits } from "@/lib/money";

describe("money arithmetic", () => {
  it("never loses a cent to floating point", () => {
    expect(sumMoney(["0.1", "0.2"])).toBe("0.3000");
    expect(sumMoney(["1000000000000.01", "0.02"])).toBe("1000000000000.0300");
  });
  it("round-trips through minor units", () => {
    expect(fromUnits(toUnits("-1234.5678"))).toBe("-1234.5678");
    expect(toUnits("1,234.50")).toBe(12345000n);
    expect(toUnits(null)).toBe(0n);
  });
});

describe("formatting", () => {
  it("groups thousands and rounds half up to the currency's decimals", () => {
    expect(fmtMoney("1234567.895", "USD")).toBe("1,234,567.90 USD");
    expect(fmtMoney("0.004", "USD")).toBe("0.00 USD");
  });
  it("uses no decimals for yen", () => {
    expect(fmtMoney("1234.5", "JPY")).toBe("1,235 JPY");
  });
  it("shows a sign for negatives and optionally for positives", () => {
    expect(fmtMoney("-5", "USD", { hideCcy: true })).toBe("-5.00");
    expect(fmtMoney("5", "USD", { hideCcy: true, signed: true })).toBe("+5.00");
  });
  it("shows a dash for missing values", () => {
    expect(fmtMoney(null)).toBe("—");
    expect(fmtMoney("")).toBe("—");
  });
  it("abbreviates large numbers", () => {
    expect(fmtCompact("2500000", "USD")).toBe("2.50M USD");
    expect(fmtCompact("1500", "EUR")).toBe("1.5K EUR");
  });
});

describe("parsing what people type", () => {
  it.each([["1,250.50", "1250.50"], ["1250.5", "1250.5"], ["$ 99", "99"], ["1.250,50", "1250.50"], ["12,5", "12.5"]])("accepts %s", (input, out) => {
    expect(parseAmount(input)).toBe(out);
  });
  it.each(["abc", "12.3.4", "", "1e5", "--5"])("rejects %s", (input) => {
    expect(parseAmount(input)).toBeNull();
  });
  it("knows what is negative", () => {
    expect(isNegative("-0.01")).toBe(true);
    expect(isNegative("0")).toBe(false);
  });
});
