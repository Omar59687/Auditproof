import type {
  DocumentRecord,
  HealthResponse,
  PageMetadataResponse,
  QueryResponse,
} from "./api-types";

/**
 * Offline / local demo fixtures strictly matching docs/API_CONTRACT.md schemas.
 * Used seamlessly when http://localhost:8000/api/v1 is not currently running.
 */

export const DEMO_HEALTH: HealthResponse = {
  status: "ok",
  llm_provider: "ollama",
  llm_model: "qwen2.5:14b",
  documents_indexed: 2,
};

export const DEMO_DOCUMENTS: DocumentRecord[] = [
  {
    doc_id: "aapl_2023_10k",
    filename: "AAPL_FY2023_10K.pdf",
    company: "Apple Inc.",
    fiscal_year: 2023,
    doc_type: "10-K",
    page_count: 80,
    ingested_at: "2026-12-25T12:00:00Z",
  },
  {
    doc_id: "aapl_2022_10k",
    filename: "AAPL_FY2022_10K.pdf",
    company: "Apple Inc.",
    fiscal_year: 2022,
    doc_type: "10-K",
    page_count: 80,
    ingested_at: "2026-12-25T11:48:00Z",
  },
];

export const DEMO_PAGE_METADATA: Record<string, PageMetadataResponse> = {
  "aapl_2023_10k:31": {
    doc_id: "aapl_2023_10k",
    page: 31,
    page_width: 612.0,
    page_height: 792.0,
    blocks: [
      {
        chunk_id: "aapl_2023_10k_p31_t1",
        source_type: "table",
        bbox: [72.0, 210.5, 540.2, 248.0],
      },
    ],
  },
  "aapl_2023_10k:24": {
    doc_id: "aapl_2023_10k",
    page: 24,
    page_width: 612.0,
    page_height: 792.0,
    blocks: [
      {
        chunk_id: "aapl_2023_10k_p24_c1",
        source_type: "chart_vlm",
        bbox: [76.0, 312.0, 536.0, 492.0],
      },
    ],
  },
};

export const DEMO_VERIFIED_RESPONSE: QueryResponse = {
  run_id: "run_20261225_001",
  verdict: "VERIFIED",
  answer:
    "−2.80% year over year. Apple's total net sales declined from $394,328 million in FY2022 to $383,285 million in FY2023 — a decrease of $11,043 million [cit_1].",
  abstention_reason: null,
  citations: [
    {
      citation_id: "cit_1",
      doc_id: "aapl_2023_10k",
      filename: "AAPL_FY2023_10K.pdf",
      company: "Apple Inc.",
      fiscal_year: 2023,
      page: 31,
      section: "Item 8 — Consolidated Statements of Operations",
      source_type: "table",
      confidence: "EXTRACTED",
      unit_scale: "millions",
      quote: "Total net sales | $ 383,285 | $ 394,328",
      bbox: [72.0, 210.5, 540.2, 248.0],
    },
  ],
  math_trace: [
    {
      step_id: "math_1",
      description: "Compute YoY revenue percentage change from FY2022 to FY2023",
      expression: "(rev_2023 - rev_2022) / rev_2022 * 100",
      inputs: {
        rev_2023: 383285.0,
        rev_2022: 394328.0,
      },
      result: -2.8005,
      unit: "%",
      sandbox_verified: true,
    },
    {
      step_id: "math_2",
      description: "Compute dollar delta in total net sales (USD in millions)",
      expression: "rev_2023 - rev_2022",
      inputs: {
        rev_2023: 383285.0,
        rev_2022: 394328.0,
      },
      result: -11043.0,
      unit: "USD millions",
      sandbox_verified: true,
    },
  ],
  verification: {
    passed: true,
    checks: [
      {
        stage: "deterministic",
        check_name: "citation_existence",
        passed: true,
        detail: "1/1 citations matched stored pages and quotes.",
      },
      {
        stage: "deterministic",
        check_name: "numeric_grounding",
        passed: true,
        detail: "All numeric values matched table cells or sandbox output within 0.5% tolerance.",
      },
      {
        stage: "entailment",
        check_name: "claim_support",
        passed: true,
        detail: "All qualitative claims strictly supported by cited evidence.",
      },
    ],
  },
  metrics: {
    query_route: "QUANT",
    retrieval_hops: 1,
    latency_ms: 3420,
    model: "qwen2.5:14b",
  },
};

export const DEMO_ABSTAINED_RESPONSE: QueryResponse = {
  run_id: "run_20261225_002",
  verdict: "ABSTAINED",
  answer: "Insufficient verified evidence to answer this question reliably.",
  abstention_reason:
    "No audited table or text in the indexed FY2023 filings reports Q4 regional breakdown for Jordan.",
  citations: [],
  math_trace: [],
  verification: {
    passed: false,
    checks: [
      {
        stage: "deterministic",
        check_name: "evidence_coverage",
        passed: false,
        detail:
          "Checked FY2023 Form 10-K Item 7 MD&A and Note 11 Segment Information; top-8 retrieved chunks did not contain requested metric.",
      },
    ],
  },
  metrics: {
    query_route: "QUANT",
    retrieval_hops: 2,
    latency_ms: 2910,
    model: "qwen2.5:14b",
  },
};

export const DEMO_CHART_INFERRED_RESPONSE: QueryResponse = {
  run_id: "run_20261225_003",
  verdict: "ABSTAINED",
  answer:
    "A bar chart crop in Item 7 visually suggests Services gross margin expanded near 70.8% in FY2023 [cit_1], but no corroborated audited table figure was retrieved for the quarterly breakdown requested.",
  abstention_reason:
    "Exact numeric claim was sourced solely from a chart_vlm visual crop (confidence: INFERRED) without corroboration from an audited table or text source.",
  citations: [
    {
      citation_id: "cit_1",
      doc_id: "aapl_2023_10k",
      filename: "AAPL_FY2023_10K.pdf",
      company: "Apple Inc.",
      fiscal_year: 2023,
      page: 24,
      section: "Item 7 — Gross Margin Visual Summary",
      source_type: "chart_vlm",
      confidence: "INFERRED",
      unit_scale: "percent",
      quote: "Chart visual reading: Services gross margin ~70.8% (FY2023)",
      bbox: [76.0, 312.0, 536.0, 492.0],
    },
  ],
  math_trace: [],
  verification: {
    passed: false,
    checks: [
      {
        stage: "deterministic",
        check_name: "citation_existence",
        passed: true,
        detail: "1/1 citations matched stored chart crop on page 24.",
      },
      {
        stage: "deterministic",
        check_name: "chart_corroboration",
        passed: false,
        detail:
          "Rejected exact-number promotion: source_type is chart_vlm (INFERRED) without corroborating table or text cell.",
      },
    ],
  },
  metrics: {
    query_route: "MIXED",
    retrieval_hops: 2,
    latency_ms: 3680,
    model: "qwen2.5:14b",
  },
};

export interface FilingExcerptRow {
  label: string;
  values: [string, string, string];
  emphasized?: boolean;
  highlighted?: boolean;
}

export const APPLE_2023_INCOME_EXCERPT: {
  company: string;
  statementTitle: string;
  unitSubtitle: string;
  printedPage: number;
  pdfPage: number;
  columns: [string, string, string];
  rows: FilingExcerptRow[];
} = {
  company: "Apple Inc.",
  statementTitle: "CONSOLIDATED STATEMENTS OF OPERATIONS",
  unitSubtitle: "(In millions, except number of shares and per-share amounts)",
  printedPage: 28,
  pdfPage: 31,
  columns: ["2023", "2022", "2021"],
  rows: [
    { label: "Products", values: ["$298,085", "$316,199", "$297,392"] },
    { label: "Services", values: ["85,200", "78,129", "68,425"] },
    {
      label: "Total net sales",
      values: ["$383,285", "$394,328", "$365,817"],
      emphasized: true,
      highlighted: true,
    },
    { label: "Cost of sales", values: ["214,137", "223,546", "212,981"] },
    {
      label: "Gross margin",
      values: ["$169,148", "$170,782", "$152,836"],
      emphasized: true,
    },
  ],
};

export interface DemoThread {
  id: string;
  title: string;
  scopeLabel: string;
  company: string;
  fiscalYears: number[];
  messages: Array<{
    id: string;
    role: "user" | "assistant";
    text: string;
    timestamp: string;
    response?: QueryResponse;
    origin?: "live" | "demo";
  }>;
}

export const INITIAL_DEMO_THREADS: DemoThread[] = [
  {
    id: "thread-apple-yoy",
    title: "Apple FY22–23 net sales",
    scopeLabel: "Apple · FY22–23",
    company: "Apple Inc.",
    fiscalYears: [2022, 2023],
    messages: [
      {
        id: "msg-u-1",
        role: "user",
        text: "How did Apple's total net sales change from FY2022 to FY2023?",
        timestamp: "10:14 AM",
      },
      {
        id: "msg-a-1",
        role: "assistant",
        text: DEMO_VERIFIED_RESPONSE.answer,
        timestamp: "10:14 AM",
        response: DEMO_VERIFIED_RESPONSE,
        origin: "demo",
      },
    ],
  },
  {
    id: "thread-jordan-abstain",
    title: "Jordan Q4 regional sales (Abstained)",
    scopeLabel: "Apple · FY2023",
    company: "Apple Inc.",
    fiscalYears: [2023],
    messages: [
      {
        id: "msg-u-2",
        role: "user",
        text: "What was Apple's Q4 FY2023 regional revenue breakdown for Jordan?",
        timestamp: "10:08 AM",
      },
      {
        id: "msg-a-2",
        role: "assistant",
        text: DEMO_ABSTAINED_RESPONSE.answer,
        timestamp: "10:08 AM",
        response: DEMO_ABSTAINED_RESPONSE,
        origin: "demo",
      },
    ],
  },
  {
    id: "thread-chart-honesty",
    title: "Services margin chart check (Inferred)",
    scopeLabel: "Apple · FY2023",
    company: "Apple Inc.",
    fiscalYears: [2023],
    messages: [
      {
        id: "msg-u-3",
        role: "user",
        text: "From the Item 7 gross margin chart, what was exact Q4 Services gross margin?",
        timestamp: "09:52 AM",
      },
      {
        id: "msg-a-3",
        role: "assistant",
        text: DEMO_CHART_INFERRED_RESPONSE.answer,
        timestamp: "09:52 AM",
        response: DEMO_CHART_INFERRED_RESPONSE,
        origin: "demo",
      },
    ],
  },
];
