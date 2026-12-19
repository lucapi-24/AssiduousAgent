import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));

import { formatWait, passwordProblem, SignupForm } from "./signup-form";

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

describe("passwordProblem", () => {
  it("asks for 12+ characters and a matching confirmation", () => {
    expect(passwordProblem("short", "short")).toMatch(/12 characters/);
    expect(passwordProblem("a long passphrase", "a long passphrasE")).toMatch(/do not match/);
    expect(passwordProblem("a long passphrase", "a long passphrase")).toBeNull();
  });
});

describe("formatWait", () => {
  it("shows seconds, then minutes", () => {
    expect(formatWait(45)).toBe("45 s");
    expect(formatWait(600)).toBe("10 min");
  });
});

describe("SignupForm", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    replace.mockReset();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  it("walks e-mail -> code -> password and signs in", async () => {
    fetchMock
      .mockResolvedValueOnce(json({ expires_in_seconds: 900, resend_after_seconds: 60 }, 202))
      .mockResolvedValueOnce(json({ ok: true }))
      .mockResolvedValueOnce(json({ ok: true }, 201));
    render(<SignupForm />);

    fireEvent.change(screen.getByLabelText("Work e-mail"), { target: { value: "a@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Send me a code" }));
    await screen.findByLabelText("6-digit code");
    expect(screen.getByRole("status")).toHaveTextContent("a@example.com");
    expect(screen.getByRole("button", { name: /Resend in/ })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("6-digit code"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify" }));
    await screen.findByLabelText("Password");

    fireEvent.change(screen.getByLabelText("Your name"), { target: { value: "A Person" } });
    fireEvent.change(screen.getByLabelText("Organisation"), { target: { value: "Acme" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a long passphrase" } });
    fireEvent.change(screen.getByLabelText("Repeat password"), {
      target: { value: "a long passphrase" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));

    const calls = fetchMock.mock.calls.map(([url, init]) => [url, JSON.parse(init.body)]);
    expect(calls).toEqual([
      ["/api/signup/code", { email: "a@example.com" }],
      ["/api/signup/verify", { email: "a@example.com", code: "123456" }],
      [
        "/api/signup/complete",
        { full_name: "A Person", organisation_name: "Acme", password: "a long passphrase" },
      ],
    ]);
  });

  it("shows the API's message and the wait when rate limited", async () => {
    fetchMock.mockResolvedValueOnce(
      json({ detail: "Too many codes requested." }, 429, { "Retry-After": "30" }),
    );
    render(<SignupForm />);
    fireEvent.change(screen.getByLabelText("Work e-mail"), { target: { value: "a@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Send me a code" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many codes requested. Try again in 30 s.",
    );
    expect(screen.getByLabelText("Work e-mail")).toBeInTheDocument();
  });

  it("does not send a password that is too short", async () => {
    fetchMock
      .mockResolvedValueOnce(json({ expires_in_seconds: 900, resend_after_seconds: 0 }, 202))
      .mockResolvedValueOnce(json({ ok: true }));
    render(<SignupForm />);
    fireEvent.change(screen.getByLabelText("Work e-mail"), { target: { value: "a@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Send me a code" }));
    fireEvent.change(await screen.findByLabelText("6-digit code"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify" }));
    const password = await screen.findByLabelText("Password");
    fireEvent.change(screen.getByLabelText("Your name"), { target: { value: "A" } });
    fireEvent.change(screen.getByLabelText("Organisation"), { target: { value: "B" } });
    fireEvent.change(password, { target: { value: "short" } });
    fireEvent.change(screen.getByLabelText("Repeat password"), { target: { value: "short" } });
    fireEvent.submit(password.closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent("12 characters");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
