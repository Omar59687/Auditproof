import { expect, test } from "@playwright/test";

test.describe("AuditProof Linear Workspace E2E", () => {
  test("renders exact Linear desktop tokens, passes 150% zoom & focus-trap checks, and completes full 5-view walkthrough with 0 console errors", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];

    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });

    await page.goto("/");

    // 1. Verify exact Linear desktop shell geometry & tokens (including 24px px-6 inset)
    await expect(page.getByRole("button", { name: /^Chat$/i })).toHaveAttribute(
      "aria-current",
      "page",
    );

    const shellStyles = await page.evaluate(() => {
      const bodyBg = getComputedStyle(document.body).backgroundColor;
      const rootFont = getComputedStyle(document.documentElement).fontSize;
      const panel = document.querySelector(".linear-main-panel") as HTMLElement | null;
      const panelStyle = panel ? getComputedStyle(panel) : null;
      const sidebar = document.querySelector("aside") as HTMLElement | null;
      const header = document.querySelector("main header") as HTMLElement | null;
      return {
        bodyBg,
        rootFont,
        sidebarWidth: sidebar ? sidebar.getBoundingClientRect().width : 0,
        panelBg: panelStyle?.backgroundColor ?? "",
        panelRadius: panelStyle?.borderRadius ?? "",
        panelBorderColor: panelStyle?.borderTopColor ?? "",
        headerPaddingLeft: header ? getComputedStyle(header).paddingLeft : "",
        overflowX:
          document.documentElement.scrollWidth >
          document.documentElement.clientWidth,
      };
    });

    expect(shellStyles.bodyBg).toBe("rgb(9, 9, 10)"); // #09090a
    expect(shellStyles.rootFont).toBe("16px");
    expect(shellStyles.sidebarWidth).toBe(244);
    expect(shellStyles.panelBg).toBe("rgb(18, 18, 19)"); // #121213
    expect(shellStyles.panelRadius).toBe("12px");
    expect(shellStyles.panelBorderColor).toBe("rgb(33, 34, 36)"); // #212224
    expect(shellStyles.headerPaddingLeft).toBe("24px");
    expect(shellStyles.overflowX).toBe(false);

    // 2. Chat / PDF Audit view: verified answer, inline citation, collapsible math trace & evidence pane
    await expect(page.getByText(/−2\.80% year over year/i)).toBeVisible();
    await expect(page.getByText(/Filing evidence/i)).toBeVisible();
    await expect(
      page.getByText("CONSOLIDATED STATEMENTS OF OPERATIONS", { exact: true }),
    ).toBeVisible();

    // Regression: 150% evidence zoom must NEVER overlap provenance footer
    const zoomIn = page.getByRole("button", { name: /Zoom in/i });
    await zoomIn.click(); // 115%
    await zoomIn.click(); // 130%
    await zoomIn.click(); // 145%
    await zoomIn.click(); // 150%
    await expect(page.getByText("150%")).toBeVisible();

    const overlapCheck = await page.evaluate(() => {
      const aside = document.querySelector('aside[aria-label="Filing evidence preview"]');
      const scrollViewport = aside?.querySelector(".overflow-auto");
      const footer = aside?.querySelector("footer");
      if (!scrollViewport || !footer) return { ok: false };
      const vRect = scrollViewport.getBoundingClientRect();
      const fRect = footer.getBoundingClientRect();
      return {
        ok: vRect.bottom <= fRect.top + 1,
        vBottom: vRect.bottom,
        fTop: fRect.top,
      };
    });
    expect(overlapCheck.ok).toBe(true);

    // Expand Audit details (Python math trace + Verification gate)
    await page.getByRole("button", { name: /Audit details/i }).click();
    await expect(page.getByText(/Python math sandbox/i)).toBeVisible();
    await expect(page.getByText(/citation_existence/i)).toBeVisible();
    await expect(page.getByRole("button", { name: /Export JSON/i })).toBeVisible();

    // Switch to Hard Abstention thread
    await page.getByRole("button", { name: /Audit chat/i }).click();
    await page.getByRole("menuitem", { name: /Jordan Q4 regional sales/i }).click();
    await expect(page.getByText(/^Abstained$/i)).toBeVisible();
    await expect(page.getByText(/regional breakdown for Jordan/i)).toBeVisible();

    // Switch to Chart Honesty thread & verify proportional bars
    await page.getByRole("button", { name: /Audit chat/i }).click();
    await page.getByRole("menuitem", { name: /Services margin chart check/i }).click();
    await expect(page.getByText(/VLM Crop · INFERRED/i)).toBeVisible();
    const chartHeights = await page.evaluate(() => {
      const b21 = document.querySelector('[data-testid="chart-bar-FY2021"]')?.getBoundingClientRect().height ?? 0;
      const b22 = document.querySelector('[data-testid="chart-bar-FY2022"]')?.getBoundingClientRect().height ?? 0;
      const b23 = document.querySelector('[data-testid="chart-bar-FY2023"]')?.getBoundingClientRect().height ?? 0;
      return { b21, b22, b23 };
    });
    expect(chartHeights.b22).toBeGreaterThan(chartHeights.b23);
    expect(chartHeights.b23).toBeGreaterThan(chartHeights.b21);

    // Start New Chat: full centered panel (no empty evidence pane), and arbitrary question abstains honestly
    await page.getByRole("button", { name: /^New chat$/i }).click();
    await expect(page.getByText(/No filing region selected/i)).not.toBeVisible();
    const composer = page.getByRole("textbox", { name: /Audit question composer/i });
    await composer.fill("What were Apple's FY2023 product net sales?");
    await page.getByRole("button", { name: /Send audit question/i }).click();
    await expect(page.getByText(/Local AuditProof backend is offline/i).or(page.getByText(/Demo mode only serves/i)).first()).toBeVisible();

    // 3. Connections & Settings view
    await page.getByRole("button", { name: /Connections & Settings/i }).click();
    await expect(
      page.getByRole("heading", { name: /Connections & Settings/i }),
    ).toBeVisible();
    const ingestToggle = page.getByRole("switch", { name: /Ingestion updates/i });
    await expect(ingestToggle).toHaveAttribute("aria-checked", "true");
    await ingestToggle.click();
    await expect(ingestToggle).toHaveAttribute("aria-checked", "false");

    // 4. Documents / PDFs view via Open documents CTA & dismissible upload drawer
    await page.getByRole("button", { name: /Open documents/i }).click();
    await expect(page.getByText("AAPL_FY2023_10K.pdf")).toBeVisible();
    await expect(page.getByText("AAPL_FY2022_10K.pdf")).toBeVisible();
    await page.getByRole("button", { name: /Upload PDF/i }).click();
    await expect(page.getByRole("heading", { name: /Ingest PDF filing/i })).toBeVisible();
    await page.getByRole("button", { name: /Hide upload panel/i }).click();
    await expect(page.getByRole("heading", { name: /Ingest PDF filing/i })).not.toBeVisible();

    // 5. Agents view
    await page.getByRole("button", { name: /^Agents$/i }).click();
    await expect(page.getByText(/AST Python Math Sandbox/i)).toBeVisible();
    await expect(page.getByText(/Two-Stage Verification Gate/i)).toBeVisible();

    // 6. Notifications view (Linear Inbox split pattern)
    await page.getByRole("button", { name: /^Notifications/i }).click();
    await expect(page.getByText(/No notification selected/i)).toBeVisible();
    await page.getByText(/PDF indexing completed/i).first().click();
    await expect(page.getByText(/Indexed AAPL_FY2023_10K\.pdf locally/i)).toBeVisible();

    // 7. Command Palette: Shift+Tab stays inside dialog & Escape restores focus
    const searchBtn = page.getByRole("button", { name: /^Search workspace$/i });
    await searchBtn.click();
    await expect(
      page.getByRole("combobox", { name: /Search filings, views, or audit prompts/i }),
    ).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    const focusInsideDialog = await page.evaluate(() => {
      const dialog = document.querySelector('[role="dialog"][aria-label="Workspace search"]');
      return Boolean(dialog && dialog.contains(document.activeElement));
    });
    expect(focusInsideDialog).toBe(true);
    await page.keyboard.press("Escape");
    await expect(searchBtn).toBeFocused();

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });

  test("keeps Send unobstructed and avoids horizontal overflow on compact 960x600 viewport", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 960, height: 600 });
    await page.goto("/");

    const composer = page.getByRole("textbox", { name: /Audit question composer/i });
    await composer.fill("How did Apple's total net sales change from FY2022 to FY2023?");
    const sendBtn = page.getByRole("button", { name: /Send audit question/i });
    await expect(sendBtn).toBeVisible();
    await sendBtn.click();

    // Evidence accessible via compact header button without crowding chat
    await page.getByRole("button", { name: /Evidence · p\. 31/i }).click();
    await expect(page.getByRole("dialog", { name: /Filing evidence drawer/i })).toBeVisible();
    await page.getByRole("button", { name: /Close filing evidence/i }).click();

    // Documents view must not force horizontal scrolling at 960px
    await page.getByRole("button", { name: /Documents \/ PDFs/i }).click();
    const docsOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
    );
    expect(docsOverflow).toBe(false);
  });
});
