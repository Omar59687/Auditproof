import { describe, expect, it } from "vitest";
import { detectTextDirection, hasRtlCharacters } from "./bidi";

describe("hasRtlCharacters", () => {
  it("detects Arabic, Hebrew, Persian, and Urdu scripts", () => {
    expect(hasRtlCharacters("مرحبا")).toBe(true);
    expect(hasRtlCharacters("שלום")).toBe(true);
    expect(hasRtlCharacters("گزارش مالی")).toBe(true);
    expect(hasRtlCharacters("مالیاتی رپورٹ")).toBe(true);
  });

  it("returns false for pure Latin, digits, punctuation, or empty strings", () => {
    expect(hasRtlCharacters("")).toBe(false);
    expect(hasRtlCharacters("Alphabet Inc. FY2024")).toBe(false);
    expect(hasRtlCharacters("$350,018 million (+13.87%)")).toBe(false);
  });
});

describe("detectTextDirection", () => {
  it("returns rtl for required mixed Arabic and English prompts and answers", () => {
    expect(
      detectTextDirection(
        "طيب بدي ياك تحكي لي بالعربي عن شو بحكي هذا الـ PDF اشرح لي بشكل سريع",
      ),
    ).toBe("rtl");

    expect(
      detectTextDirection(
        "الـ PDF يتحدث عن تقرير شركة Alphabet Inc. للسنة المالية 2024، ويحتوي على معلومات...",
      ),
    ).toBe("rtl");

    expect(
      detectTextDirection("كم كانت إيرادات Alphabet Inc. في FY2024؟"),
    ).toBe("rtl");
  });

  it("returns ltr for pure English, empty strings, and punctuation-only inputs", () => {
    expect(detectTextDirection("What were Alphabet's 2024 revenues?")).toBe("ltr");
    expect(detectTextDirection("")).toBe("ltr");
    expect(detectTextDirection("   ")).toBe("ltr");
    expect(detectTextDirection("$350,018 million")).toBe("ltr");
    expect(detectTextDirection("HI؟")).toBe("ltr");
  });

  it("returns rtl when first strong directional letter is RTL even with many English tokens", () => {
    expect(
      detectTextDirection(
        "ملخص Consolidated Statements of Income and Comprehensive Income for Alphabet Inc.",
      ),
    ).toBe("rtl");
  });

  it("returns rtl when RTL ratio meets threshold even if starting with English acronym", () => {
    expect(
      detectTextDirection("PDF يتحدث عن نتائج شركة ألفابت للسنة المالية"),
    ).toBe("rtl");
  });

  it("returns ltr when English dominates and starts first", () => {
    expect(
      detectTextDirection(
        "Alphabet Inc. reported total revenue of $350,018 million in FY2024 (موجز).",
      ),
    ).toBe("ltr");
  });

  it("strips citations, URLs, fenced code blocks, and inline code before counting", () => {
    expect(
      detectTextDirection(
        "```mermaid\nflowchart TD\n  A[\"Long English Diagram Node\"] --> B[\"Revenue Details\"]\n```\nملخص سريع للتقرير",
      ),
    ).toBe("rtl");

    expect(
      detectTextDirection(
        "ملخص https://example.com/very/long/english/url/path/with/many/words [cit_1] [cit_2]",
      ),
    ).toBe("rtl");

    expect(
      detectTextDirection(
        "```text\nمحتوى عربي طويل داخل كتلة برمجية\n```\nPure English summary here.",
      ),
    ).toBe("ltr");

    expect(
      detectTextDirection("`نموذج_عربي` English summary text only."),
    ).toBe("ltr");
  });
});
