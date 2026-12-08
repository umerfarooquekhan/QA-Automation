import * as TabsPrimitive from "@radix-ui/react-tabs";
import { cn } from "@/lib/cn";

export const Tabs = TabsPrimitive.Root;
export const TabsContent = TabsPrimitive.Content;

export function TabsList({ className, ...props }: TabsPrimitive.TabsListProps) {
  return <TabsPrimitive.List className={cn("flex flex-wrap border-b border-line px-5", className)} {...props} />;
}

/** Underlined tab with an optional count, as in the Review design. */
export function TabsTrigger({ className, count, children, ...props }: TabsPrimitive.TabsTriggerProps & { count?: number }) {
  return (
    <TabsPrimitive.Trigger
      className={cn(
        "-mb-px mr-[18px] min-h-11 cursor-pointer border-0 border-b-2 border-transparent bg-transparent px-1 text-sm font-medium text-muted data-[state=active]:border-ink data-[state=active]:font-[650] data-[state=active]:text-ink",
        className,
      )}
      {...props}
    >
      {children}
      {count !== undefined ? <span className="ml-1 font-medium text-faint">{count}</span> : null}
    </TabsPrimitive.Trigger>
  );
}
