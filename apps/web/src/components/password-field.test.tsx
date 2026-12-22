import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { PasswordField } from "./password-field";

it("shows and hides the password without submitting the form or losing the text", () => {
  render(<PasswordField label="Password" name="password" />);
  const input = screen.getByLabelText("Password");
  fireEvent.change(input, { target: { value: "a long passphrase" } });
  expect(input).toHaveAttribute("type", "password");

  const eye = screen.getByRole("button", { name: "Show password" });
  expect(eye).toHaveAttribute("type", "button");
  fireEvent.click(eye);
  expect(input).toHaveAttribute("type", "text");
  expect(input).toHaveValue("a long passphrase");

  fireEvent.click(screen.getByRole("button", { name: "Hide password" }));
  expect(input).toHaveAttribute("type", "password");
});
