import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { MfaPanel, setupKey } from "./mfa";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show(enabled: boolean) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MfaPanel enabled={enabled} />
    </QueryClientProvider>,
  );
}

test("the setup key is read from the otpauth link", () => {
  expect(setupKey("otpauth://totp/EAP:a%40b?secret=JBSWY3DPEHPK3PXP&issuer=EAP")).toBe("JBSW Y3DP EHPK 3PXP");
  expect(setupKey("otpauth://totp/x")).toBe("");
});

test("setting up shows the key and recovery codes, then asks for a code", async () => {
  const fetch = vi.fn().mockResolvedValue(
    new Response(
      JSON.stringify({ otpauth_uri: "otpauth://totp/x?secret=ABCDEFGH", recovery_codes: ["a1-b2", "c3-d4"] }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );
  vi.stubGlobal("fetch", fetch);
  show(false);
  fireEvent.click(screen.getByRole("button", { name: "Set up" }));
  expect(await screen.findByText("ABCD EFGH")).toBeTruthy();
  expect(screen.getByText("a1-b2")).toBeTruthy();
  expect(fetch.mock.calls[0][0]).toBe("/backend/api/v1/auth/mfa/enroll");
  expect(screen.getByRole("button", { name: "Turn on" })).toBeTruthy();
});

test("turning it off needs a code", () => {
  show(true);
  expect(screen.getByLabelText("Code from your authenticator app")).toHaveProperty("required", true);
  expect(screen.getByRole("button", { name: "Turn off" })).toBeTruthy();
});

function answer(...responses: [number, unknown][]) {
  const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>();
  for (const [status, body] of responses)
    fetch.mockResolvedValueOnce(new Response(status === 204 ? null : JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

test("confirming the code turns it on", async () => {
  const fetch = answer(
    [200, { otpauth_uri: "otpauth://totp/x?secret=ABCDEFGH", recovery_codes: ["a1"] }],
    [204, null],
  );
  show(false);
  fireEvent.click(screen.getByRole("button", { name: "Set up" }));
  const input = await screen.findByLabelText("Code from your authenticator app");
  fireEvent.change(input, { target: { value: "123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
  expect(await screen.findByText(/Two-step sign-in is on/)).toBeTruthy();
  const [url, init = {}] = fetch.mock.calls[1];
  expect(url).toBe("/backend/api/v1/auth/mfa/verify");
  expect(JSON.parse(String(init.body))).toEqual({ code: "123456" });
});

test("a wrong code shows the server's reason and keeps the setup open", async () => {
  answer(
    [200, { otpauth_uri: "otpauth://totp/x?secret=ABCDEFGH", recovery_codes: ["a1"] }],
    [400, { title: "Bad Request", status: 400, detail: "Invalid code" }],
  );
  show(false);
  fireEvent.click(screen.getByRole("button", { name: "Set up" }));
  fireEvent.change(await screen.findByLabelText("Code from your authenticator app"), {
    target: { value: "000000" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
  expect(await screen.findByText("Invalid code")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Turn on" })).toBeTruthy();
});

test("turning it off with a valid code says so", async () => {
  const fetch = answer([204, null]);
  show(true);
  fireEvent.change(screen.getByLabelText("Code from your authenticator app"), {
    target: { value: "654321" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Turn off" }));
  expect(await screen.findByText("Two-step sign-in is off.")).toBeTruthy();
  expect(fetch.mock.calls[0][0]).toBe("/backend/api/v1/auth/mfa/disable");
});
