import { describe, it, expect } from "vitest";
import { ROUTES, preloadPageFor } from "./App";

describe("the route table", () => {
  it("gives every route a chunk", () => {
    for (const route of ROUTES) {
      expect({ path: route.path, hasChunk: Boolean(route.chunk) }).toEqual({
        path: route.path,
        hasChunk: true,
      });
    }
  });

  it("says who each route is for", () => {
    const kinds = new Set(["anyone", "pending", "approved", "admin"]);
    for (const route of ROUTES) {
      expect({ path: route.path, known: kinds.has(route.access) }).toEqual({
        path: route.path,
        known: true,
      });
    }
  });

  it("shares one chunk between the two tenant URLs", () => {
    const tenant = ROUTES.filter((r) => r.path.startsWith("/tenants"));
    expect(tenant).toHaveLength(2);
    expect(tenant[0].chunk).toBe(tenant[1].chunk);
  });
});

describe("preloading the page a URL names", () => {
  it("picks the route the URL matches, parameters and all", () => {
    const cases = [
      ["/login", "/login"],
      ["/", "/"],
      ["/jobs/abc-123", "/jobs/:jobId"],
      ["/projects/p1", "/projects/:projectId"],
      ["/clips", "/clips"],
      ["/ab-test/a,b", "/ab-test/:jobIds"],
      ["/tenants/new", "/tenants/new"],
      ["/tenants/t1", "/tenants/:tenantId"],
      ["/admin", "/admin"],
      ["/profile", "/profile"],
    ];
    for (const [url, expected] of cases) {
      expect([url, preloadPageFor(url)?.path]).toEqual([url, expected]);
    }
  });

  it("leaves a URL no route answers alone", () => {
    expect(preloadPageFor("/nothing/here")).toBe(undefined);
  });

  it("actually starts the page loading", async () => {
    const route = preloadPageFor("/login");
    await route.chunk.load();
    expect(route.chunk.component).toBeTypeOf("function");
  });
});
