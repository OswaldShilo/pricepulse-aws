/** One fixed colour per category, so a category reads the same on every chart. */
const COLORS: Record<string, string> = {
  Produce: "#2e9e5b",
  Grocery: "#d9a400",
  Dairy: "#3b7dd8",
  Bakery: "#e0603e",
  Beverages: "#8a5a3c",
  Snacks: "#c2417a",
  Household: "#64748b",
  "Personal Care": "#20a39e",
  Frozen: "#6d5bd0",
  Pantry: "#9a9a2e",
};

export const categoryColor = (c: string) => COLORS[c] ?? "#8b8f84";
