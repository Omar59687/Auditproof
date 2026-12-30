import type {
  Citation,
  DocumentProfileLaneCounts,
  DocumentProfileSection,
  DocumentRecord,
  HealthResponse,
  OverviewChartPointItem,
  OverviewDocumentSummary,
  OverviewKpiItem,
  PageMetadataResponse,
  QueryResponse,
  WorkspaceDocumentProfile,
  WorkspaceOverviewResponse,
} from "./api-types";
import type {
  AuditThread,
  CompanyWorkspace,
  WorkspaceTocNode,
} from "./workspace-types";

/**
 * Offline / local demo fixtures strictly matching docs/API_CONTRACT.md schemas.
 * Used seamlessly when http://localhost:8000/api/v1 is not currently running.
 */

export const DEMO_HEALTH: HealthResponse = {
  status: "ok",
  llm_provider: "ollama",
  llm_model: "qwen2.5:14b",
  documents_indexed: 5,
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

export const ALL_DEMO_DOCUMENTS: DocumentRecord[] = [
  ...DEMO_DOCUMENTS,
  {
    doc_id: "aapl_2021_10k",
    filename: "AAPL_FY2021_10K.pdf",
    company: "Apple Inc.",
    fiscal_year: 2021,
    doc_type: "10-K",
    page_count: 78,
    ingested_at: "2026-12-24T17:15:00Z",
  },
  {
    doc_id: "msft_2024_10k",
    filename: "MSFT_FY2024_10K.pdf",
    company: "Microsoft Corp.",
    fiscal_year: 2024,
    doc_type: "10-K",
    page_count: 108,
    ingested_at: "2026-12-26T09:20:00Z",
  },
  {
    doc_id: "msft_2023_10k",
    filename: "MSFT_FY2023_10K.pdf",
    company: "Microsoft Corp.",
    fiscal_year: 2023,
    doc_type: "10-K",
    page_count: 104,
    ingested_at: "2026-12-26T09:05:00Z",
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

const AAPL_REV_CITATION: Citation = {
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
};

const AAPL_GM_CITATION: Citation = {
  citation_id: "cit_gm",
  doc_id: "aapl_2023_10k",
  filename: "AAPL_FY2023_10K.pdf",
  company: "Apple Inc.",
  fiscal_year: 2023,
  page: 31,
  section: "Item 8 — Consolidated Statements of Operations",
  source_type: "table",
  confidence: "EXTRACTED",
  unit_scale: "millions",
  quote: "Gross margin | $ 169,148 | $ 170,782 | $ 152,836",
  bbox: [72.0, 290.0, 540.2, 322.0],
};

const AAPL_OPINC_CITATION: Citation = {
  citation_id: "cit_opinc",
  doc_id: "aapl_2023_10k",
  filename: "AAPL_FY2023_10K.pdf",
  company: "Apple Inc.",
  fiscal_year: 2023,
  page: 31,
  section: "Item 8 — Consolidated Statements of Operations",
  source_type: "table",
  confidence: "EXTRACTED",
  unit_scale: "millions",
  quote: "Operating income | $ 114,301 | $ 119,437 | $ 108,949",
  bbox: [72.0, 388.0, 540.2, 418.0],
};

const AAPL_NETINC_CITATION: Citation = {
  citation_id: "cit_ni",
  doc_id: "aapl_2023_10k",
  filename: "AAPL_FY2023_10K.pdf",
  company: "Apple Inc.",
  fiscal_year: 2023,
  page: 31,
  section: "Item 8 — Consolidated Statements of Operations",
  source_type: "table",
  confidence: "EXTRACTED",
  unit_scale: "millions",
  quote: "Net income | $ 96,995 | $ 99,803 | $ 94,680",
  bbox: [72.0, 446.0, 540.2, 476.0],
};

const MSFT_REV_CITATION: Citation = {
  citation_id: "cit_msft_1",
  doc_id: "msft_2024_10k",
  filename: "MSFT_FY2024_10K.pdf",
  company: "Microsoft Corp.",
  fiscal_year: 2024,
  page: 56,
  section: "Item 8 — Income Statements",
  source_type: "table",
  confidence: "EXTRACTED",
  unit_scale: "millions",
  quote: "Total revenue | $ 245,122 | $ 211,915 | $ 198,270",
  bbox: [72.0, 184.0, 540.0, 218.0],
};

const MSFT_GM_CITATION: Citation = {
  citation_id: "cit_msft_2",
  doc_id: "msft_2024_10k",
  filename: "MSFT_FY2024_10K.pdf",
  company: "Microsoft Corp.",
  fiscal_year: 2024,
  page: 56,
  section: "Item 8 — Income Statements",
  source_type: "table",
  confidence: "EXTRACTED",
  unit_scale: "millions",
  quote: "Gross margin | $ 171,008 | $ 146,052 | $ 135,620",
  bbox: [72.0, 250.0, 540.0, 282.0],
};

const MSFT_OPINC_CITATION: Citation = {
  citation_id: "cit_msft_3",
  doc_id: "msft_2024_10k",
  filename: "MSFT_FY2024_10K.pdf",
  company: "Microsoft Corp.",
  fiscal_year: 2024,
  page: 56,
  section: "Item 8 — Income Statements",
  source_type: "table",
  confidence: "EXTRACTED",
  unit_scale: "millions",
  quote: "Operating income | $ 109,433 | $ 88,523 | $ 83,383",
  bbox: [72.0, 344.0, 540.0, 376.0],
};

const MSFT_NETINC_CITATION: Citation = {
  citation_id: "cit_msft_4",
  doc_id: "msft_2024_10k",
  filename: "MSFT_FY2024_10K.pdf",
  company: "Microsoft Corp.",
  fiscal_year: 2024,
  page: 56,
  section: "Item 8 — Income Statements",
  source_type: "table",
  confidence: "EXTRACTED",
  unit_scale: "millions",
  quote: "Net income | $ 88,136 | $ 72,361 | $ 72,738",
  bbox: [72.0, 412.0, 540.0, 444.0],
};

export const DEMO_VERIFIED_RESPONSE: QueryResponse = {
  run_id: "run_20261225_001",
  verdict: "VERIFIED",
  answer:
    "−2.80% year over year. Apple's total net sales declined from $394,328 million in FY2022 to $383,285 million in FY2023 — a decrease of $11,043 million [cit_1].",
  abstention_reason: null,
  citations: [AAPL_REV_CITATION],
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

export const DEMO_MSFT_VERIFIED_RESPONSE: QueryResponse = {
  run_id: "run_20261226_001",
  verdict: "VERIFIED",
  answer:
    "+15.67% year over year. Microsoft's total revenue increased from $211,915 million in FY2023 to $245,122 million in FY2024 — an expansion of $33,207 million [cit_msft_1].",
  abstention_reason: null,
  citations: [MSFT_REV_CITATION],
  math_trace: [
    {
      step_id: "math_msft_1",
      description: "Compute YoY revenue percentage growth from FY2023 to FY2024",
      expression: "(rev_2024 - rev_2023) / rev_2023 * 100",
      inputs: {
        rev_2024: 245122.0,
        rev_2023: 211915.0,
      },
      result: 15.67,
      unit: "%",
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
        detail: "1/1 citations matched MSFT_FY2024_10K.pdf page 56.",
      },
      {
        stage: "deterministic",
        check_name: "numeric_grounding",
        passed: true,
        detail: "All reported numbers match audited Income Statements table cells.",
      },
      {
        stage: "entailment",
        check_name: "claim_support",
        passed: true,
        detail: "Qualitative statement fully entailed by cited evidence.",
      },
    ],
  },
  metrics: {
    query_route: "QUANT",
    retrieval_hops: 1,
    latency_ms: 2840,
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

const APPLE_TOC_NODES: WorkspaceTocNode[] = [
  {
    id: "toc-aapl-1",
    docId: "aapl_2023_10k",
    title: "Item 1 — Business Overview & Product Lines",
    sectionType: "Cover",
    status: "Indexed",
    page: 4,
    chunks: 26,
    citation: {
      ...AAPL_REV_CITATION,
      citation_id: "toc_aapl_1",
      page: 4,
      section: "Item 1 — Business",
      source_type: "text",
      quote: "The Company designs, manufactures and markets smartphones, personal computers, tablets, wearables and accessories.",
    },
  },
  {
    id: "toc-aapl-1a",
    docId: "aapl_2023_10k",
    title: "Item 1A — Risk Factors & Supply Chain Concentration",
    sectionType: "Risk Factors",
    status: "Indexed",
    page: 8,
    chunks: 48,
    citation: {
      ...AAPL_REV_CITATION,
      citation_id: "toc_aapl_1a",
      page: 8,
      section: "Item 1A — Risk Factors",
      source_type: "text",
      quote: "Substantially all of the Company's hardware products are manufactured by outsourcing partners located primarily in Asia.",
    },
  },
  {
    id: "toc-aapl-7",
    docId: "aapl_2023_10k",
    title: "Item 7 — MD&A & Services Gross Margin Chart",
    sectionType: "MD&A",
    status: "Chart VLM",
    page: 24,
    chunks: 34,
    citation: DEMO_CHART_INFERRED_RESPONSE.citations[0],
  },
  {
    id: "toc-aapl-8",
    docId: "aapl_2023_10k",
    title: "Item 8 — Consolidated Statements of Operations",
    sectionType: "Financials",
    status: "Table",
    page: 31,
    chunks: 18,
    citation: AAPL_REV_CITATION,
  },
  {
    id: "toc-aapl-n11",
    docId: "aapl_2023_10k",
    title: "Note 11 — Segment Information & Geographic Data",
    sectionType: "Footnotes",
    status: "Table",
    page: 54,
    chunks: 14,
    citation: {
      ...AAPL_REV_CITATION,
      citation_id: "toc_aapl_n11",
      page: 54,
      section: "Note 11 — Segment Information",
      quote: "Americas $162,560 | Europe $94,294 | Greater China $72,559 | Japan $24,257 | Rest of Asia Pacific $29,615",
    },
  },
];

const MSFT_TOC_NODES: WorkspaceTocNode[] = [
  {
    id: "toc-msft-7",
    docId: "msft_2024_10k",
    title: "Item 7 — Intelligent Cloud & Azure Growth MD&A",
    sectionType: "MD&A",
    status: "Indexed",
    page: 41,
    chunks: 44,
    citation: {
      ...MSFT_REV_CITATION,
      citation_id: "toc_msft_7",
      page: 41,
      section: "Item 7 — MD&A",
      source_type: "text",
      quote: "Intelligent Cloud revenue increased $17.5 billion or 20% driven by Azure and other cloud services.",
    },
  },
  {
    id: "toc-msft-8",
    docId: "msft_2024_10k",
    title: "Item 8 — Consolidated Income Statements",
    sectionType: "Financials",
    status: "Table",
    page: 56,
    chunks: 22,
    citation: MSFT_REV_CITATION,
  },
  {
    id: "toc-msft-n21",
    docId: "msft_2024_10k",
    title: "Note 21 — Segment Information & Geographic Data",
    sectionType: "Footnotes",
    status: "Table",
    page: 94,
    chunks: 16,
    citation: {
      ...MSFT_REV_CITATION,
      citation_id: "toc_msft_n21",
      page: 94,
      section: "Note 21 — Segment Information",
      quote: "Productivity and Business Processes $77,728 | Intelligent Cloud $105,362 | More Personal Computing $62,032",
    },
  },
];

export const INITIAL_WORKSPACES: CompanyWorkspace[] = [
  {
    id: "ws_apple",
    name: "Apple Inc.",
    ticker: "AAPL",
    description: "FY2021–FY2023 SEC Form 10-K audited filings",
    icon: "apple",
    color: "obsidian",
    createdAt: "2026-12-24T10:00:00Z",
    kpis: [
      {
        id: "aapl-rev",
        label: "Total Net Sales",
        value: "$383,285M",
        delta: "-2.80%",
        deltaDirection: "down",
        trendNote: "Down $11.0B vs FY2022",
        sourceNote: "FY2023 10-K · p. 31",
        citation: AAPL_REV_CITATION,
      },
      {
        id: "aapl-gm",
        label: "Gross Margin",
        value: "44.1%",
        delta: "+0.82%",
        deltaDirection: "up",
        trendNote: "Expanded +82 bps YoY",
        sourceNote: "FY2023 10-K · p. 31",
        citation: AAPL_GM_CITATION,
      },
      {
        id: "aapl-opinc",
        label: "Operating Income",
        value: "$114,301M",
        delta: "-4.30%",
        deltaDirection: "down",
        trendNote: "29.8% operating margin",
        sourceNote: "FY2023 10-K · p. 31",
        citation: AAPL_OPINC_CITATION,
      },
      {
        id: "aapl-ni",
        label: "Net Income",
        value: "$96,995M",
        delta: "-2.81%",
        deltaDirection: "down",
        trendNote: "$6.13 diluted EPS",
        sourceNote: "FY2023 10-K · p. 31",
        citation: AAPL_NETINC_CITATION,
      },
    ],
    chartSeries: [
      {
        period: "FY2020",
        revenue: 274515,
        netIncome: 57411,
        grossMarginPct: 38.2,
        netMarginPct: 20.9,
        sourceLabel: "FY2021 10-K · Item 8",
        citation: AAPL_REV_CITATION,
      },
      {
        period: "FY2021",
        revenue: 365817,
        netIncome: 94680,
        operatingIncome: 108949,
        grossMarginPct: 41.8,
        operatingMarginPct: 29.8,
        netMarginPct: 25.9,
        sourceLabel: "FY2023 10-K · p. 31",
        citation: AAPL_REV_CITATION,
      },
      {
        period: "FY2022",
        revenue: 394328,
        netIncome: 99803,
        operatingIncome: 119437,
        grossMarginPct: 43.3,
        operatingMarginPct: 30.3,
        netMarginPct: 25.3,
        sourceLabel: "FY2023 10-K · p. 31",
        citation: AAPL_REV_CITATION,
      },
      {
        period: "FY2023",
        revenue: 383285,
        netIncome: 96995,
        operatingIncome: 114301,
        grossMarginPct: 44.1,
        operatingMarginPct: 29.8,
        netMarginPct: 25.3,
        sourceLabel: "FY2023 10-K · p. 31",
        citation: AAPL_REV_CITATION,
      },
    ],
    tocNodes: APPLE_TOC_NODES,
  },
  {
    id: "ws_msft",
    name: "Microsoft Corp.",
    ticker: "MSFT",
    description: "FY2023–FY2024 SEC Form 10-K audited filings",
    icon: "windows",
    color: "cobalt",
    createdAt: "2026-12-26T09:00:00Z",
    kpis: [
      {
        id: "msft-rev",
        label: "Total Revenue",
        value: "$245,122M",
        delta: "+15.67%",
        deltaDirection: "up",
        trendNote: "Up $33.2B vs FY2023",
        sourceNote: "FY2024 10-K · p. 56",
        citation: MSFT_REV_CITATION,
      },
      {
        id: "msft-gm",
        label: "Gross Margin",
        value: "69.8%",
        delta: "+0.85%",
        deltaDirection: "up",
        trendNote: "Expanded +85 bps YoY",
        sourceNote: "FY2024 10-K · p. 56",
        citation: MSFT_GM_CITATION,
      },
      {
        id: "msft-opinc",
        label: "Operating Income",
        value: "$109,433M",
        delta: "+23.62%",
        deltaDirection: "up",
        trendNote: "44.6% operating margin",
        sourceNote: "FY2024 10-K · p. 56",
        citation: MSFT_OPINC_CITATION,
      },
      {
        id: "msft-ni",
        label: "Net Income",
        value: "$88,136M",
        delta: "+21.80%",
        deltaDirection: "up",
        trendNote: "$11.80 diluted EPS",
        sourceNote: "FY2024 10-K · p. 56",
        citation: MSFT_NETINC_CITATION,
      },
    ],
    chartSeries: [
      {
        period: "FY2021",
        revenue: 168088,
        netIncome: 61271,
        grossMarginPct: 68.9,
        netMarginPct: 36.5,
        sourceLabel: "FY2023 10-K · Item 8",
        citation: MSFT_REV_CITATION,
      },
      {
        period: "FY2022",
        revenue: 198270,
        netIncome: 72738,
        operatingIncome: 83383,
        grossMarginPct: 68.4,
        operatingMarginPct: 42.1,
        netMarginPct: 36.7,
        sourceLabel: "FY2024 10-K · p. 56",
        citation: MSFT_REV_CITATION,
      },
      {
        period: "FY2023",
        revenue: 211915,
        netIncome: 72361,
        operatingIncome: 88523,
        grossMarginPct: 68.9,
        operatingMarginPct: 41.8,
        netMarginPct: 34.1,
        sourceLabel: "FY2024 10-K · p. 56",
        citation: MSFT_REV_CITATION,
      },
      {
        period: "FY2024",
        revenue: 245122,
        netIncome: 88136,
        operatingIncome: 109433,
        grossMarginPct: 69.8,
        operatingMarginPct: 44.6,
        netMarginPct: 36.0,
        sourceLabel: "FY2024 10-K · p. 56",
        citation: MSFT_REV_CITATION,
      },
    ],
    tocNodes: MSFT_TOC_NODES,
  },
  {
    id: "ws_nvda",
    name: "NVIDIA Corp.",
    ticker: "NVDA",
    description: "Empty starter workspace — upload 10-K or 10-Q PDFs to begin auditing",
    icon: "cpu",
    color: "emerald",
    createdAt: "2026-12-28T14:30:00Z",
    kpis: [],
    chartSeries: [],
    tocNodes: [],
  },
];

export const INITIAL_DEMO_THREADS: AuditThread[] = [
  {
    id: "thread-apple-yoy",
    workspaceId: "ws_apple",
    title: "Apple FY22–23 net sales",
    scopeLabel: "Apple Inc. · FY22–23",
    company: "Apple Inc.",
    fiscalYears: [2022, 2023],
    starred: true,
    updatedAt: "10:14 AM",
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
    workspaceId: "ws_apple",
    title: "Jordan Q4 regional sales (Abstained)",
    scopeLabel: "Apple Inc. · FY2023",
    company: "Apple Inc.",
    fiscalYears: [2023],
    starred: false,
    updatedAt: "10:08 AM",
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
    workspaceId: "ws_apple",
    title: "Services margin chart check (Inferred)",
    scopeLabel: "Apple Inc. · FY2023",
    company: "Apple Inc.",
    fiscalYears: [2023],
    starred: false,
    updatedAt: "09:52 AM",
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
  {
    id: "thread-msft-rev",
    workspaceId: "ws_msft",
    title: "Microsoft FY23–24 revenue growth",
    scopeLabel: "Microsoft Corp. · FY23–24",
    company: "Microsoft Corp.",
    fiscalYears: [2023, 2024],
    starred: true,
    updatedAt: "Yesterday",
    messages: [
      {
        id: "msg-u-msft-1",
        role: "user",
        text: "How did Microsoft's total revenue grow from FY2023 to FY2024?",
        timestamp: "Yesterday",
      },
      {
        id: "msg-a-msft-1",
        role: "assistant",
        text: DEMO_MSFT_VERIFIED_RESPONSE.answer,
        timestamp: "Yesterday",
        response: DEMO_MSFT_VERIFIED_RESPONSE,
        origin: "demo",
      },
    ],
  },
];

export const SUGGESTED_AUDIT_PROMPTS: Record<string, string[]> = {
  ws_apple: [
    "How did Apple's total net sales change from FY2022 to FY2023?",
    "What was Apple's Q4 FY2023 regional revenue breakdown for Jordan?",
    "From the Item 7 gross margin chart, what was exact Q4 Services gross margin?",
  ],
  ws_msft: [
    "How did Microsoft's total revenue grow from FY2023 to FY2024?",
    "Compare Microsoft's operating margin in FY2023 vs FY2024",
    "What was Microsoft's Q4 regional breakdown for Jordan?",
  ],
  default: [
    "Summarize YoY total revenue change across the indexed 10-K filings",
    "Compute gross margin percentage using the Python math sandbox",
    "List every Item 8 consolidated financial table indexed in this workspace",
  ],
};

function parsePeriodYear(period: string): number | null {
  const match = period.match(/\d{4}/);
  return match ? Number.parseInt(match[0], 10) : null;
}

function formatMillions(value: number): string {
  return `$${Math.round(value).toLocaleString("en-US")}M`;
}

function formatPctDelta(current: number, previous: number): {
  delta: string;
  direction: "up" | "down" | "flat";
} {
  if (previous === 0) {
    return { delta: "0.00%", direction: "flat" };
  }
  const pct = ((current - previous) / Math.abs(previous)) * 100;
  if (Math.abs(pct) < 0.005) {
    return { delta: "0.00%", direction: "flat" };
  }
  return {
    delta: `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`,
    direction: pct > 0 ? "up" : "down",
  };
}

function findFinancialWorkspaceForDoc(
  doc: DocumentRecord,
  preferredWorkspace: CompanyWorkspace | null,
  allWorkspaces: CompanyWorkspace[],
): CompanyWorkspace | null {
  if (doc.doc_type !== "10-K" && doc.doc_type !== "10-Q") {
    return null;
  }
  const docCompany = doc.company.toLowerCase();
  const candidates = preferredWorkspace
    ? [preferredWorkspace, ...allWorkspaces.filter((w) => w.id !== preferredWorkspace.id)]
    : allWorkspaces;
  for (const candidate of candidates) {
    if (candidate.kpis.length === 0 && candidate.chartSeries.length === 0) {
      continue;
    }
    const candidateName = candidate.name.toLowerCase();
    const matchesByWorkspace = doc.workspace_id === candidate.id;
    const matchesByCompany =
      docCompany.includes(candidateName.split(" ")[0]) ||
      candidateName.includes(docCompany.split(" ")[0]);
    if (matchesByWorkspace || matchesByCompany) {
      return candidate;
    }
  }
  return null;
}

function toOverviewKpi(
  kpi: CompanyWorkspace["kpis"][number],
): OverviewKpiItem {
  return {
    id: kpi.id,
    label: kpi.label,
    value: kpi.value,
    delta: kpi.delta,
    delta_direction: kpi.deltaDirection,
    trend_note: kpi.trendNote,
    source_note: kpi.sourceNote,
    citation: kpi.citation,
  };
}

function roundOneDecimal(value: number): number {
  return Math.round(value * 10) / 10;
}

function deriveOperatingMarginPct(
  point: CompanyWorkspace["chartSeries"][number],
): number | null {
  if (
    point.operatingMarginPct !== undefined &&
    point.operatingMarginPct !== null
  ) {
    return point.operatingMarginPct;
  }
  if (
    point.operatingIncome !== undefined &&
    point.operatingIncome !== null &&
    point.revenue !== null &&
    point.revenue !== 0
  ) {
    return roundOneDecimal((point.operatingIncome / Math.abs(point.revenue)) * 100);
  }
  return null;
}

function deriveNetMarginPct(
  point: CompanyWorkspace["chartSeries"][number],
): number | null {
  if (point.netMarginPct !== undefined && point.netMarginPct !== null) {
    return point.netMarginPct;
  }
  if (point.netIncome !== null && point.revenue !== null && point.revenue !== 0) {
    return roundOneDecimal((point.netIncome / Math.abs(point.revenue)) * 100);
  }
  return null;
}

function toOverviewChartPoint(
  point: CompanyWorkspace["chartSeries"][number],
): OverviewChartPointItem {
  return {
    period: point.period,
    revenue: point.revenue,
    net_income: point.netIncome,
    operating_income: point.operatingIncome ?? null,
    gross_margin_pct: point.grossMarginPct,
    operating_margin_pct: deriveOperatingMarginPct(point),
    net_margin_pct: deriveNetMarginPct(point),
    source_label: point.sourceLabel,
    citation: point.citation,
  };
}

function buildDemoDocumentProfile(
  docs: DocumentRecord[],
  workspace: CompanyWorkspace | null,
  allWorkspaces: CompanyWorkspace[],
  selectedDocId: string | null,
): WorkspaceDocumentProfile | null {
  if (docs.length === 0) return null;

  const selectedDoc = selectedDocId
    ? docs.find((d) => d.doc_id === selectedDocId) ?? null
    : null;
  const scopedDocs = selectedDoc ? [selectedDoc] : docs;
  const scopedDocMap = new Map(scopedDocs.map((d) => [d.doc_id, d]));

  const candidateWorkspaces = workspace
    ? [workspace, ...allWorkspaces.filter((w) => w.id !== workspace.id)]
    : allWorkspaces;
  const seenNodeIds = new Set<string>();
  const matchedNodes: WorkspaceTocNode[] = [];
  for (const ws of candidateWorkspaces) {
    for (const node of ws.tocNodes ?? []) {
      if (seenNodeIds.has(node.id)) continue;
      if (scopedDocMap.has(node.docId)) {
        seenNodeIds.add(node.id);
        matchedNodes.push(node);
      }
    }
  }

  // Fallback to workspace TOC nodes if documents don't match by docId directly
  const nodesToUse =
    matchedNodes.length > 0
      ? matchedNodes
      : !selectedDoc && workspace
        ? workspace.tocNodes ?? []
        : [];

  const nodesByDoc = new Map<string, WorkspaceTocNode[]>();
  for (const node of nodesToUse) {
    const list = nodesByDoc.get(node.docId) ?? [];
    list.push(node);
    nodesByDoc.set(node.docId, list);
  }

  const sections: DocumentProfileSection[] = [];
  const laneCounts: DocumentProfileLaneCounts = {
    text: 0,
    table: 0,
    ocr: 0,
    chart_vlm: 0,
  };

  for (const [docId, docNodes] of nodesByDoc.entries()) {
    const doc = scopedDocMap.get(docId);
    const maxDocPage = doc ? Math.max(1, doc.page_count) : 1;
    const sorted = [...docNodes].sort((a, b) => a.page - b.page);

    for (let i = 0; i < sorted.length; i += 1) {
      const node = sorted[i];
      const nextNode = sorted[i + 1];
      const startPage = Math.max(1, node.page);
      const rawEndPage = nextNode
        ? Math.max(startPage, nextNode.page - 1)
        : Math.max(startPage, maxDocPage);
      const pageSpan = Math.max(1, rawEndPage - startPage + 1);
      const chunkCount = Math.max(0, node.chunks);
      const tableCount =
        node.status === "Table" ? Math.max(1, Math.round(chunkCount / 3)) : 0;

      if (node.status === "Table") {
        laneCounts.table += chunkCount;
      } else if (node.status === "OCR") {
        laneCounts.ocr += chunkCount;
      } else if (node.status === "Chart VLM") {
        laneCounts.chart_vlm += chunkCount;
      } else {
        laneCounts.text += chunkCount;
      }

      sections.push({
        id: node.id,
        doc_id: node.docId,
        title: node.title,
        start_page: startPage,
        end_page: rawEndPage,
        page_span: pageSpan,
        chunk_count: chunkCount,
        table_count: tableCount,
        citation: node.citation,
      });
    }
  }

  const totalPages = scopedDocs.reduce((acc, d) => acc + d.page_count, 0);
  const sumChunks =
    laneCounts.text + laneCounts.table + laneCounts.ocr + laneCounts.chart_vlm;
  const totalChunks = sumChunks > 0 ? sumChunks : Math.max(0, totalPages * 2);
  if (sumChunks === 0 && totalPages > 0) {
    laneCounts.text = totalChunks;
  }
  const totalTables = sections.reduce((acc, s) => acc + s.table_count, 0);

  return {
    total_pages: totalPages,
    total_chunks: totalChunks,
    total_tables: totalTables,
    lane_counts: laneCounts,
    sections,
  };
}

/**
 * Builds an offline demo WorkspaceOverviewResponse matching docs/API_CONTRACT.md
 * so multi-PDF selection and mixed general/financial PDF states behave identically
 * when the local FastAPI backend is unavailable.
 */
export function buildDemoWorkspaceOverview(
  workspace: CompanyWorkspace | null,
  allWorkspaces: CompanyWorkspace[],
  docs: DocumentRecord[],
  selectedDocId?: string | null,
): WorkspaceOverviewResponse {
  const normalizedSelectedDocId =
    selectedDocId && selectedDocId.trim().length > 0 ? selectedDocId.trim() : null;

  const docOwnerMap = new Map<string, CompanyWorkspace | null>();
  const documentsSummary: OverviewDocumentSummary[] = docs.map((doc) => {
    const owner = findFinancialWorkspaceForDoc(doc, workspace, allWorkspaces);
    docOwnerMap.set(doc.doc_id, owner);
    return {
      doc_id: doc.doc_id,
      display_name: doc.display_name || doc.filename,
      fiscal_year: doc.fiscal_year,
      has_financial_data: owner !== null,
      metrics_found: owner ? owner.kpis.length : 0,
    };
  });

  const financialDocumentCount = documentsSummary.filter((d) => d.has_financial_data).length;
  const generalDocumentCount = documentsSummary.length - financialDocumentCount;
  const mode =
    docs.length === 0
      ? "empty"
      : financialDocumentCount === 0
        ? "general"
        : "financial";

  if (mode !== "financial") {
    return {
      workspace_id: workspace?.id ?? null,
      selected_doc_id: normalizedSelectedDocId,
      total_documents: docs.length,
      financial_document_count: financialDocumentCount,
      general_document_count: generalDocumentCount,
      mode,
      documents_summary: documentsSummary,
      kpis: [],
      chart_series: [],
      table_insights: null,
      document_profile: buildDemoDocumentProfile(
        docs,
        workspace,
        allWorkspaces,
        normalizedSelectedDocId,
      ),
    };
  }

  const selectedDoc = normalizedSelectedDocId
    ? docs.find((d) => d.doc_id === normalizedSelectedDocId) ?? null
    : null;

  if (selectedDoc) {
    const owner = docOwnerMap.get(selectedDoc.doc_id) ?? null;
    if (!owner) {
      return {
        workspace_id: workspace?.id ?? null,
        selected_doc_id: selectedDoc.doc_id,
        total_documents: docs.length,
        financial_document_count: financialDocumentCount,
        general_document_count: generalDocumentCount,
        mode,
        documents_summary: documentsSummary,
        kpis: [],
        chart_series: [],
        table_insights: null,
        document_profile: buildDemoDocumentProfile(
          docs,
          workspace,
          allWorkspaces,
          selectedDoc.doc_id,
        ),
      };
    }

    const displayName = selectedDoc.display_name || selectedDoc.filename;
    const scopedSeries = owner.chartSeries.filter((point) => {
      const yr = parsePeriodYear(point.period);
      return yr === null || yr <= selectedDoc.fiscal_year;
    });
    const finalSeries = (scopedSeries.length > 0 ? scopedSeries : owner.chartSeries).slice(-3);
    const latestPoint = finalSeries[finalSeries.length - 1];
    const prevPoint = finalSeries.length > 1 ? finalSeries[finalSeries.length - 2] : null;
    const ownerLatestYear =
      owner.chartSeries.length > 0
        ? parsePeriodYear(owner.chartSeries[owner.chartSeries.length - 1].period)
        : null;

    if (ownerLatestYear === selectedDoc.fiscal_year) {
      return {
        workspace_id: workspace?.id ?? owner.id,
        selected_doc_id: selectedDoc.doc_id,
        total_documents: docs.length,
        financial_document_count: financialDocumentCount,
        general_document_count: generalDocumentCount,
        mode,
        documents_summary: documentsSummary,
        kpis: owner.kpis.map(toOverviewKpi),
        chart_series: finalSeries.map(toOverviewChartPoint),
        table_insights: null,
        document_profile: buildDemoDocumentProfile(
          docs,
          workspace,
          allWorkspaces,
          selectedDoc.doc_id,
        ),
      };
    }

    const baseCitation = latestPoint?.citation ?? owner.kpis[0].citation;
    const docCitation: Citation = {
      ...baseCitation,
      doc_id: selectedDoc.doc_id,
      filename: selectedDoc.filename,
      fiscal_year: selectedDoc.fiscal_year,
    };
    const latestRev = latestPoint?.revenue ?? null;
    const prevRev = prevPoint?.revenue ?? null;
    const latestNi = latestPoint?.netIncome ?? null;
    const prevNi = prevPoint?.netIncome ?? null;
    const latestGm = latestPoint?.grossMarginPct ?? null;
    const prevGm = prevPoint?.grossMarginPct ?? null;

    const revDelta =
      latestRev !== null && prevRev !== null
        ? formatPctDelta(latestRev, prevRev)
        : { delta: null, direction: "flat" as const };
    const niDelta =
      latestNi !== null && prevNi !== null
        ? formatPctDelta(latestNi, prevNi)
        : { delta: null, direction: "flat" as const };
    const gmDiff =
      latestGm !== null && prevGm !== null ? latestGm - prevGm : null;

    const kpis: OverviewKpiItem[] = latestPoint
      ? [
          ...(latestRev !== null
            ? [
                {
                  id: `${selectedDoc.doc_id}-rev`,
                  label: "Total Revenue",
                  value: formatMillions(latestRev),
                  delta: revDelta.delta,
                  delta_direction: revDelta.direction,
                  trend_note:
                    prevPoint && prevRev !== null
                      ? `${latestRev >= prevRev ? "Up" : "Down"} ${formatMillions(
                          Math.abs(latestRev - prevRev),
                        )} vs ${prevPoint.period}`
                      : `Single period (${latestPoint.period})`,
                  source_note: `${displayName} · p. ${docCitation.page}`,
                  citation: docCitation,
                },
              ]
            : []),
          ...(latestGm !== null
            ? [
                {
                  id: `${selectedDoc.doc_id}-gm`,
                  label: "Gross Margin",
                  value: `${latestGm.toFixed(1)}%`,
                  delta:
                    gmDiff !== null
                      ? `${gmDiff > 0 ? "+" : ""}${gmDiff.toFixed(2)}%`
                      : null,
                  delta_direction:
                    gmDiff === null || Math.abs(gmDiff) < 0.005
                      ? ("flat" as const)
                      : gmDiff > 0
                        ? ("up" as const)
                        : ("down" as const),
                  trend_note:
                    gmDiff !== null && prevPoint
                      ? `${gmDiff >= 0 ? "Expanded" : "Contracted"} ${Math.abs(
                          Math.round(gmDiff * 100),
                        )} bps vs ${prevPoint.period}`
                      : `Single period (${latestPoint.period})`,
                  source_note: `${displayName} · p. ${docCitation.page}`,
                  citation: docCitation,
                },
              ]
            : []),
          ...(latestNi !== null
            ? [
                {
                  id: `${selectedDoc.doc_id}-ni`,
                  label: "Net Income",
                  value: formatMillions(latestNi),
                  delta: niDelta.delta,
                  delta_direction: niDelta.direction,
                  trend_note:
                    prevPoint && prevNi !== null
                      ? `${latestNi >= prevNi ? "Up" : "Down"} ${formatMillions(
                          Math.abs(latestNi - prevNi),
                        )} vs ${prevPoint.period}`
                      : `Single period (${latestPoint.period})`,
                  source_note: `${displayName} · p. ${docCitation.page}`,
                  citation: docCitation,
                },
              ]
            : []),
        ]
      : [];

    return {
      workspace_id: workspace?.id ?? owner.id,
      selected_doc_id: selectedDoc.doc_id,
      total_documents: docs.length,
      financial_document_count: financialDocumentCount,
      general_document_count: generalDocumentCount,
      mode,
      documents_summary: documentsSummary,
      kpis,
      chart_series: finalSeries.map((pt) => ({
        period: pt.period,
        revenue: pt.revenue,
        net_income: pt.netIncome,
        operating_income: pt.operatingIncome ?? null,
        gross_margin_pct: pt.grossMarginPct,
        operating_margin_pct: deriveOperatingMarginPct(pt),
        net_margin_pct: deriveNetMarginPct(pt),
        source_label: `${displayName} · p. ${docCitation.page}`,
        citation: docCitation,
      })),
      table_insights: null,
      document_profile: buildDemoDocumentProfile(
        docs,
        workspace,
        allWorkspaces,
        selectedDoc.doc_id,
      ),
    };
  }

  const primaryOwner =
    (workspace && workspace.kpis.length > 0 ? workspace : null) ??
    docs.map((d) => docOwnerMap.get(d.doc_id)).find((w): w is CompanyWorkspace => w !== null) ??
    null;

  return {
    workspace_id: workspace?.id ?? null,
    selected_doc_id: null,
    total_documents: docs.length,
    financial_document_count: financialDocumentCount,
    general_document_count: generalDocumentCount,
    mode,
    documents_summary: documentsSummary,
    kpis: primaryOwner ? primaryOwner.kpis.map(toOverviewKpi) : [],
    chart_series: primaryOwner ? primaryOwner.chartSeries.map(toOverviewChartPoint) : [],
    table_insights: null,
    document_profile: buildDemoDocumentProfile(docs, workspace, allWorkspaces, null),
  };
}
