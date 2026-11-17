import { expect, test } from "@playwright/test";

test("demo E2E is isolated from FastAPI and labels synthetic_test material", async ({ page }) => {
  const apiRequests: string[] = [];
  page.on("request", (request) => {
    const pathname = new URL(request.url()).pathname;
    if (pathname.startsWith("/api/")) apiRequests.push(request.method() + " " + pathname);
  });

  await page.goto("/");
  await expect(page.locator(".demo-mode-note")).toContainText("synthetic_test");
  await expect(page.locator(".demo-mode-note")).toContainText("非知乎真实帖子");
  await expect(page.getByTestId("start-story")).toBeEnabled();
  await page.getByTestId("start-story").click();
  await expect(page.getByText("问题 1 / 4")).toBeVisible();
  expect(apiRequests).toEqual([]);
});
