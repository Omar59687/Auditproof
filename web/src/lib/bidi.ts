export type TextDirection = "rtl" | "ltr";

const RTL_SCRIPT_REGEX =
  /[\u0591-\u07FF\u08A0-\u08FF\uFB1D-\uFDFD\uFE70-\uFEFC]/;
const RTL_LETTER_GLOBAL_REGEX =
  /(?=[\u0591-\u07FF\u08A0-\u08FF\uFB1D-\uFDFD\uFE70-\uFEFC])\p{L}/gu;
const LATIN_LETTER_GLOBAL_REGEX = /[A-Za-z]/g;
const DIRECTIONAL_LETTER_REGEX =
  /((?=[\u0591-\u07FF\u08A0-\u08FF\uFB1D-\uFDFD\uFE70-\uFEFC])\p{L})|[A-Za-z]/u;

function stripNonProseTokens(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`[^`\n]*`/g, " ")
    .replace(/https?:\/\/\S+/gi, " ")
    .replace(/\[cit_\d+\]/gi, " ");
}

/**
 * Returns true if the input contains any character from RTL scripts
 * (Arabic, Hebrew, Persian, Urdu, or presentation forms).
 */
export function hasRtlCharacters(text: string): boolean {
  return RTL_SCRIPT_REGEX.test(text);
}

/**
 * Determines the primary paragraph reading direction for mixed-script prose.
 *
 * Strips citation markers, URLs, fenced code blocks, and inline code spans
 * before counting directional letters so technical tokens do not flip RTL
 * paragraphs back to LTR.
 */
export function detectTextDirection(text: string): TextDirection {
  if (!text) return "ltr";
  const cleaned = stripNonProseTokens(text);
  const rtlMatches = cleaned.match(RTL_LETTER_GLOBAL_REGEX);
  const rtlCount = rtlMatches ? rtlMatches.length : 0;
  if (rtlCount === 0) return "ltr";

  const latinMatches = cleaned.match(LATIN_LETTER_GLOBAL_REGEX);
  const latinCount = latinMatches ? latinMatches.length : 0;

  if (rtlCount >= latinCount * 0.35) {
    return "rtl";
  }

  const firstStrong = DIRECTIONAL_LETTER_REGEX.exec(cleaned);
  return firstStrong?.[1] ? "rtl" : "ltr";
}
