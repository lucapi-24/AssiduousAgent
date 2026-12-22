"use client";

import { useId, useState, type InputHTMLAttributes } from "react";

import { EyeIcon, EyeOffIcon } from "./icons";
import { INPUT } from "./ui";

/** A password box with an eye button that shows or hides what is being typed. */
export function PasswordField({
  label,
  ...props
}: Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "id" | "className"> & { label: string }) {
  const id = useId();
  const [visible, setVisible] = useState(false);
  const Icon = visible ? EyeOffIcon : EyeIcon;
  return (
    <div className="flex flex-col gap-1 text-sm">
      <label htmlFor={id}>{label}</label>
      <div className="relative">
        <input
          id={id}
          type={visible ? "text" : "password"}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className={`${INPUT} w-full pr-11`}
          {...props}
        />
        <button
          type="button"
          onClick={() => setVisible(!visible)}
          aria-label={`${visible ? "Hide" : "Show"} ${label.toLowerCase()}`}
          aria-controls={id}
          className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-lg text-zinc-500 hover:text-ink focus-visible:outline-2 focus-visible:outline-brand"
        >
          <Icon className="size-[18px]" />
        </button>
      </div>
    </div>
  );
}
