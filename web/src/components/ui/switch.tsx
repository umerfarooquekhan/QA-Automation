import * as SwitchPrimitive from "@radix-ui/react-switch";
import { useId, type ReactNode } from "react";

type Props = {
  checked: boolean;
  onCheckedChange: (v: boolean) => void;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
};

/** Labelled on/off row. The whole 44x44 area around the track is clickable. */
export function SwitchRow({ checked, onCheckedChange, label, description, disabled }: Props) {
  const id = useId();
  return (
    <div className="flex items-start justify-between gap-3.5">
      <div>
        <label htmlFor={id} className="cursor-pointer font-semibold">
          {label}
        </label>
        {description ? (
          <div id={`${id}-d`} className="text-[13px] text-muted">
            {description}
          </div>
        ) : null}
      </div>
      <SwitchPrimitive.Root
        id={id}
        checked={checked}
        onCheckedChange={onCheckedChange}
        disabled={disabled}
        aria-describedby={description ? `${id}-d` : undefined}
        className="group relative size-11 shrink-0 cursor-pointer rounded-[var(--radius-control)] border-0 bg-transparent p-0 disabled:cursor-not-allowed disabled:opacity-60"
      >
        <span className="absolute top-2.5 left-0 h-6 w-11 rounded-full bg-faint transition-colors group-data-[state=checked]:bg-ink" />
        <SwitchPrimitive.Thumb className="absolute top-3 left-0.5 block size-5 rounded-full bg-white transition-transform data-[state=checked]:translate-x-5" />
      </SwitchPrimitive.Root>
    </div>
  );
}
