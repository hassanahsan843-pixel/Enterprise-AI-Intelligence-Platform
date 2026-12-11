import { expect, test } from "vitest";

import { toBody } from "./resource";
import type { Field } from "./sections";

const fields: Field[] = [
  { name: "display_name", label: "Name", type: "text" },
  { name: "department_id", label: "Department", type: "select" },
  { name: "role_ids", label: "Roles", type: "multi" },
  { name: "clearance_level", label: "Clearance", type: "select" },
  { name: "enabled", label: "Enabled", type: "checkbox" },
  { name: "condition", label: "Condition", type: "json" },
];

function form(values: [string, string][]): FormData {
  const data = new FormData();
  for (const [name, value] of values) data.append(name, value);
  return data;
}

test("values are converted to the types the API expects", () => {
  const sent = toBody(
    form([
      ["display_name", "Ann"],
      ["role_ids", "a"],
      ["role_ids", "b"],
      ["clearance_level", "2"],
      ["enabled", "on"],
      ["condition", '{"x": 1}'],
    ]),
    fields,
    false,
  );
  expect(sent).toEqual({
    display_name: "Ann",
    department_id: null,
    role_ids: ["a", "b"],
    clearance_level: 2,
    enabled: true,
    condition: { x: 1 },
  });
});

test("editing without choosing roles leaves them alone", () => {
  expect(toBody(form([["display_name", "Ann"]]), fields, true)).not.toHaveProperty("role_ids");
});
