import { expect, test } from "@playwright/test";

async function createStandardRun(page: import("@playwright/test").Page) {
  await page.goto("/");
  await page.getByTestId("start-story").click();
  await page.getByRole("button", { name: /职业转型/ }).click();
  await page.getByTestId("wizard-next").click();
  await expect(page.getByText("问题 2 / 4")).toBeVisible();
  await page.getByRole("button", { name: /沉浸体验/ }).click();
  await page.getByTestId("wizard-next").click();
  await expect(page.getByText("问题 3 / 4")).toBeVisible();
  await page.getByRole("button", { name: /成长蜕变/ }).click();
  await page.getByTestId("wizard-next").click();
  await expect(page.getByText("问题 4 / 4")).toBeVisible();
  await page.getByRole("button", { name: "跳过本题" }).click();
  await page.getByTestId("wizard-next").click();
  await expect(page.getByRole("heading", { name: /你的故事意图/ })).toBeVisible();
  await page.getByRole("button", { name: /生成故事开场/ }).click();
  await expect(page.getByRole("heading", { name: /故事，从这里开始/ })).toBeVisible();
  await page.getByRole("button", { name: /换一个/ }).click();
  await expect(page.getByRole("heading", { name: "留下的理由" })).toBeVisible();
  await page.getByRole("button", { name: /确认开局/ }).click();
  await expect(page.getByTestId("choice-1")).toBeVisible();
}

async function createDeepRun(page: import("@playwright/test").Page) {
  await page.goto("/");
  await page.getByTestId("start-story").click();
  await page.getByRole("button", { name: /人生重大选择/ }).click();
  await page.getByTestId("wizard-next").click();
  await page.getByRole("button", { name: /深度体验/ }).click();
  await page.getByTestId("wizard-next").click();
  await page.getByRole("button", { name: /成长蜕变/ }).click();
  await page.getByTestId("wizard-next").click();
  await page.getByRole("button", { name: "跳过本题" }).click();
  await page.getByTestId("wizard-next").click();
  await page.getByRole("button", { name: /生成故事开场/ }).click();
  await expect(page.getByRole("heading", { name: /故事，从这里开始/ })).toBeVisible();
  await page.getByRole("button", { name: /确认开局/ }).click();
  await expect(page.getByTestId("choice-1")).toBeVisible();
}

test("standard route, source trace, branch retention, replay and refresh recovery", async ({ page }) => {
  await createStandardRun(page);
  for (let decision = 1; decision <= 5; decision++) {
    await expect(page.locator(".story-progress-label")).toContainText("第 " + decision + " / 5 次关键选择");
    await page.getByTestId("choice-1").click();
    if (decision < 5) await expect(page.locator(".story-progress-label")).toContainText("第 " + (decision + 1) + " / 5 次关键选择");
  }
  await expect(page.getByRole("heading", { name: /这一次，你走到了这里/ })).toBeVisible();
  await expect(page.getByText("合成测试素材 · 非知乎真实帖子").first()).toBeVisible();
  await page.getByRole("button", { name: /展开完整分支图/ }).click();
  await expect(page.getByText("未选路线仍保留")).toBeVisible();
  await page.getByRole("button", { name: /返回故事/ }).click();
  await expect(page.getByRole("heading", { name: /这一次，你走到了这里/ })).toBeVisible();
  await page.getByRole("button", { name: /再走一次/ }).click();
  await expect(page.locator(".story-progress-label")).toContainText("第 1 / 5 次关键选择");
  await page.getByTestId("choice-2").click();
  await expect(page.locator(".story-progress-label")).toContainText("第 2 / 5 次关键选择");
  await page.reload();
  await expect(page.locator(".story-progress-label")).toContainText("第 2 / 5 次关键选择");
  await expect(page.getByTestId("choice-1")).toBeVisible();
  await page.getByRole("link", { name: "我的故事" }).click();
  await expect(page.getByText("进行中").first()).toBeVisible();
});

test("deep route completes eight decisions and restores a compact branch tree after refresh", async ({ page }) => {
  test.setTimeout(60000);
  await createDeepRun(page);
  for (let decision = 1; decision <= 8; decision++) {
    await expect(page.locator(".story-progress-label")).toContainText("第 " + decision + " / 8 次关键选择");
    await page.getByTestId("choice-2").click();
    if (decision < 8) {
      await expect(page.locator(".story-progress-label")).toContainText("第 " + (decision + 1) + " / 8 次关键选择");
    }
    if (decision === 4) {
      await page.reload();
      await expect(page.locator(".story-progress-label")).toContainText("第 5 / 8 次关键选择");
    }
  }
  await expect(page.getByRole("heading", { name: /这一次，你走到了这里/ })).toBeVisible();
  await expect(page.getByText("8 次选择").first()).toBeVisible();
  await expect(page.getByText("浏览器未能写入本地存档")).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("heading", { name: /这一次，你走到了这里/ })).toBeVisible();
  await expect(page.getByText("8 次选择").first()).toBeVisible();
});

test("four-question wizard has no free-text input and fits a mobile viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.locator("input, textarea")).toHaveCount(0);
  await page.getByTestId("start-story").click();
  await expect(page.getByText("问题 1 / 4")).toBeVisible();
  const dimensions = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, viewport: window.innerWidth }));
  expect(dimensions.width).toBeLessThanOrEqual(dimensions.viewport);
  await page.getByRole("button", { name: /把下一段人生交给未知/ }).click();
  await page.getByTestId("wizard-next").click();
  await expect(page.getByText("问题 2 / 4")).toBeVisible();
});


test("mobile branch map stays within the viewport and scrolls inside its own panel", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await createStandardRun(page);
  for (let decision = 1; decision <= 5; decision++) {
    await page.getByTestId("choice-1").click();
  }
  await expect(page.getByRole("heading", { name: /这一次，你走到了这里/ })).toBeVisible();
  await page.getByRole("button", { name: /展开完整分支图/ }).click();
  await expect(page.getByText("左右滑动查看后续章节与保留路线")).toBeVisible();
  const metrics = await page.evaluate(() => {
    const region = document.querySelector<HTMLElement>(".branch-map-scroll");
    return {
      viewport: window.innerWidth,
      pageWidth: document.documentElement.scrollWidth,
      scrollWidth: region?.scrollWidth ?? 0,
      clientWidth: region?.clientWidth ?? 0,
      overflowX: region ? getComputedStyle(region).overflowX : "missing",
    };
  });
  expect(metrics.pageWidth).toBeLessThanOrEqual(metrics.viewport);
  expect(metrics.scrollWidth).toBeGreaterThanOrEqual(metrics.clientWidth);
  expect(metrics.overflowX).toMatch(/auto|scroll/);
});
