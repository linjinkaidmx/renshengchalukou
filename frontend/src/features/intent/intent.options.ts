import catalog from "../../mocks/demo-catalog.json";

export interface LabelOption {
  id: string;
  label: string;
  description?: string;
}

export const DEMO_CATALOG = catalog;
export const TOPIC_OPTIONS = catalog.topics as LabelOption[];
export const GENRE_OPTIONS = catalog.genres as LabelOption[];
export const CHARACTER_OPTIONS = catalog.characters as LabelOption[];
export const EVENT_OPTIONS = catalog.events as LabelOption[];

export const DURATION_OPTIONS = [
  { id: "quick", label: "快速体验", detail: "3—4 分钟", decisions: "2—3 次关键选择", targetMinutes: [3, 4] as [number, number], targetDecisions: [2, 3] as [number, number] },
  { id: "standard", label: "沉浸体验", detail: "10—15 分钟", decisions: "4—5 次关键选择", targetMinutes: [10, 15] as [number, number], targetDecisions: [4, 5] as [number, number] },
  { id: "deep", label: "深度体验", detail: "20—30 分钟", decisions: "6—8 次关键选择", targetMinutes: [20, 30] as [number, number], targetDecisions: [6, 8] as [number, number] },
] as const;
