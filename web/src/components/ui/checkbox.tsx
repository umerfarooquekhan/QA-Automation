import * as CheckboxPrimitive from "@radix-ui/react-checkbox";
import { Check, Minus } from "lucide-react";
import { cn } from "@/lib/cn";

type Props = {
  checked: boolean | "indeterminate";
  onCheckedChange: (v: boolean) => void;
  label: string; // accessible name (rows have no visible label)
  className?: string;
};

/** 18px box inside a 44px hit area. */
export function Checkbox({ checked, onCheckedChange, label, className }: Props) {
  return (
    <CheckboxPrimitive.Root
      checked={checked}
      onCheckedChange={(v) => onCheckedChange(v === true)}
      aria-label={label}
      className={cn(
        "group inline-flex size-11 cursor-pointer items-center justify-center rounded-[var(--radius-control)] border-0 bg-transparent p-0",
        className,
      )}
    >
      <span className="flex size-[18px] items-center justify-center rounded-[5px] border border-line-strong bg-surface group-data-[state=checked]:border-ink group-data-[state=checked]:bg-ink group-data-[state=indeterminate]:border-ink group-data-[state=indeterminate]:bg-ink">
        <CheckboxPrimitive.Indicator className="text-white">
          {checked === "indeterminate" ? <Minus className="size-3.5" strokeWidth={2.4} aria-hidden="true" /> : <Check className="size-3.5" strokeWidth={2.4} aria-hidden="true" />}
        </CheckboxPrimitive.Indicator>
      </span>
    </CheckboxPrimitive.Root>
  );
}
