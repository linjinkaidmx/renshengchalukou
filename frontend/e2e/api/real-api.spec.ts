import { expect, test } from "@playwright/test";

test("browser -> FastAPI -> Story Weaver Skill, and empty approved catalog blocks play", async ({ page }) => {
  const catalogResponsePromise = page.waitForResponse((response) =>
    response.url().includes("/api/v1/story-weaver/catalog") &&
    response.request().method() === "GET",
  );

  await page.goto("/");
  const catalogResponse = await catalogResponsePromise;
  expect(catalogResponse.status()).toBe(200);
  expect(catalogResponse.headers()["x-story-weaver-engine"]).toBe("story-weaver-python-skill");

  const catalog = await catalogResponse.json();
  expect(catalog.mode).toBe("api");
  expect(catalog.synthetic_test).toBe(false);
  expect(catalog.playable_opening_available).toBe(false);
  expect(catalog.topics).toEqual([]);
  expect(catalog.genres).toEqual([]);
  expect(catalog.skill_execution.command).toBe("cards");
  expect(catalog.skill_execution.exit_code).toBe(0);
  expect(catalog.skill_execution.script_path).toContain("story_weaver.py");
  expect(catalog.skill_execution.call_id).toBeTruthy();

  await expect(page.getByTestId("empty-catalog-gate")).toBeVisible();
  await expect(page.getByTestId("skill-execution-evidence")).toContainText("FastAPI 已执行 Story Weaver Python Skill");
  await expect(page.getByTestId("skill-execution-evidence")).toContainText(/调用编号：sw-/);
  await expect(page.getByTestId("start-story")).toBeDisabled();
  await expect(page.getByTestId("start-story")).toContainText("当前暂无可玩素材");
});

test("the four visible question cards are fetched from the real Skill and empty topic/genre tags stay unavailable", async ({ page }) => {
  const cardsResponsePromise = page.waitForResponse((response) =>
    response.url().includes("/api/v1/story-weaver/intent-cards") &&
    response.request().method() === "GET",
  );
  await page.goto("/guide/1");
  const response = await cardsResponsePromise;
  expect(response.status()).toBe(200);
  expect(response.headers()["x-story-weaver-engine"]).toBe("story-weaver-python-skill");
  const body = await response.json();
  expect(body.schema_version).toBe("story-weaver.ask-cards.v1");
  expect(body.demo_only).toBe(false);
  expect(body.cards.map((card: { card_id: string }) => card.card_id)).toEqual(["topic", "duration", "genre", "restrictions"]);
  expect(body.cards.every((card: { allow_custom_input: boolean }) => card.allow_custom_input === false)).toBe(true);
  expect(body.cards.find((card: { card_id: string }) => card.card_id === "topic").options).toEqual([]);
  expect(body.cards.find((card: { card_id: string }) => card.card_id === "genre").options).toEqual([]);
  expect(body.playable_opening_available).toBe(false);
  expect(body.skill_execution.command).toBe("cards");
  expect(body.skill_execution.exit_code).toBe(0);
  await expect(page.getByText("问题 1 / 4")).toBeVisible();
  await expect(page.getByTestId("wizard-next")).toBeDisabled();
});

test("four-question Intent and opening search are real browser HTTP calls and remain gated", async ({ page }) => {
  await page.goto("/");

  const validation = await page.evaluate(async () => {
    const response = await fetch("/api/v1/story-weaver/intent/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        answers: {
          topicTags: ["career_change"],
          random: false,
          durationTier: "standard",
          primaryGenre: "realistic_choice",
          secondaryGenre: null,
          unlimitedGenre: false,
          genderPreference: "no_preference",
          requiredCharacterTags: [],
          excludedCharacterTags: [],
          requiredEventTags: [],
          excludedEventTags: [],
          q4Skipped: true,
        },
      }),
    });
    return {
      status: response.status,
      engine: response.headers.get("x-story-weaver-engine"),
      body: await response.json(),
    };
  });

  expect(validation.status).toBe(200);
  expect(validation.engine).toBe("story-weaver-python-skill");
  expect(validation.body.valid).toBe(true);
  expect(validation.body.intent.schema_version).toBe("story-weaver.intent.v1");
  expect(validation.body.playable_opening_available).toBe(false);
  expect(validation.body.validation_scope).toBe("schema_and_taxonomy_only");
  expect(validation.body.skill_execution.command).toBe("intent");
  expect(validation.body.skill_execution.exit_code).toBe(0);

  const openingSearch = await page.evaluate(async (intent) => {
    const response = await fetch("/api/v1/story-weaver/openings/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ intent }),
    });
    return { status: response.status, body: await response.json() };
  }, validation.body.intent);

  expect(openingSearch.status).toBe(200);
  expect(openingSearch.body.candidates).toEqual([]);
  expect(openingSearch.body.playable_opening_available).toBe(false);
  expect(openingSearch.body.notice).toContain("可玩开场");
  expect(openingSearch.body.skill_execution.command).toBe("cards");
});


test("demo-route remains a synthetic Skill fixture and never becomes a production opening", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const response = await fetch("/api/v1/story-weaver/demo-route", { method: "POST" });
    return {
      status: response.status,
      engine: response.headers.get("x-story-weaver-engine"),
      body: await response.json(),
    };
  });

  expect(result.status).toBe(200);
  expect(result.engine).toBe("story-weaver-python-skill");
  expect(result.body.mode).toBe("synthetic_test");
  expect(result.body.test_only).toBe(true);
  expect(result.body.synthetic_test).toBe(true);
  expect(result.body.skill_execution.command).toBe("demo-route");
  expect(result.body.skill_execution.exit_code).toBe(0);
});
