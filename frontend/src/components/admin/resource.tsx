"use client";

import { useState, type FormEvent } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch } from "@/lib/api";
import { useCan } from "@/lib/permissions";
import type { Field, Row, Section } from "./sections";

const rowSchema = z.looseObject({ id: z.string() });
const pageSchema = z.object({ items: z.array(rowSchema), next_cursor: z.string().nullish() });
// Some lists (providers) are plain arrays.
const optionsSchema = z.union([z.array(rowSchema), pageSchema.transform((page) => page.items)]);
const control = "rounded-md border border-border bg-background px-3 py-2";

function show(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  if (typeof value === "string" && /^\d{4}-\d\d-\d\dT/.test(value)) {
    return new Date(value).toLocaleString();
  }
  return String(value);
}

function Input({ field, row }: { field: Field; row: Row | null }) {
  const { permissions } = useCan();
  const options = useQuery({
    queryKey: ["options", field.from?.path],
    queryFn: () => apiFetch(`${field.from!.path}?limit=100`, optionsSchema),
    enabled: field.from !== undefined,
  });
  const value = (row ? row[field.name] : field.initial) ?? undefined;
  const choices: [string, string][] = field.ownPermissions
    ? permissions.map((code) => [code, code])
    : field.from
      ? (options.data ?? []).map((o) => [o.id, String((o as Row)[field.from!.label])])
      : (field.options ?? []);

  if (field.type === "checkbox") {
    return (
      <label className="flex items-center gap-2 py-2">
        <input type="checkbox" name={field.name} defaultChecked={value === true} />
        {field.label}
      </label>
    );
  }
  let element;
  if (field.type === "select" || field.type === "multi") {
    const multiple = field.type === "multi";
    const chosen = multiple ? ((value as string[]) ?? []) : String(value ?? "");
    element = (
      <select
        // Remount when the options arrive, so the current value is selected.
        key={choices.length}
        name={field.name}
        multiple={multiple}
        required={field.required}
        defaultValue={chosen}
        className={`${control} ${multiple ? "h-32" : ""}`}
      >
        {!multiple && !field.required && <option value="">—</option>}
        {choices.map(([id, label]) => (
          <option key={id} value={id}>
            {label}
          </option>
        ))}
      </select>
    );
  } else if (field.type === "json") {
    element = (
      <textarea
        name={field.name}
        required={field.required}
        rows={4}
        defaultValue={value ? JSON.stringify(value, null, 2) : ""}
        placeholder='{"==": [{"var": "resource.classification"}, 3]}'
        className={`${control} w-96 font-mono text-xs`}
      />
    );
  } else {
    element = (
      <input
        name={field.name}
        type={field.type}
        step={field.type === "number" ? "any" : undefined}
        required={field.required}
        defaultValue={value === undefined ? "" : String(value)}
        className={control}
      />
    );
  }
  return (
    <label className="flex flex-col gap-1">
      {field.label}
      {element}
      {options.error && <span className="text-red-600">Could not load the choices.</span>}
    </label>
  );
}

/** Turn the form into the request body. Empty optional values are left out when editing. */
export function toBody(form: FormData, fields: Field[], editing: boolean): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const field of fields) {
    const raw = String(form.get(field.name) ?? "");
    if (field.type === "checkbox") result[field.name] = form.get(field.name) === "on";
    else if (field.type === "multi") {
      const chosen = form.getAll(field.name).map(String);
      // An untouched role list must not wipe the roles a user already has.
      if (chosen.length || !(editing && field.name === "role_ids")) result[field.name] = chosen;
    } else if (raw === "") {
      if (!field.required && field.type === "select") result[field.name] = null;
    } else if (field.type === "json") result[field.name] = JSON.parse(raw);
    else if (field.type === "number" || field.name === "clearance_level") {
      result[field.name] = Number(raw);
    } else result[field.name] = raw;
  }
  return result;
}

export function Resource({ section }: { section: Section }) {
  const client = useQueryClient();
  const [editing, setEditing] = useState<Row | "new" | null>(null);
  const [message, setMessage] = useState("");
  const list = useInfiniteQuery({
    queryKey: ["admin", section.path],
    queryFn: ({ pageParam }) =>
      apiFetch(
        `${section.path}?limit=50${pageParam ? `&cursor=${encodeURIComponent(pageParam)}` : ""}`,
        pageSchema,
      ),
    initialPageParam: "",
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
  const rows = (list.data?.pages.flatMap((page) => page.items) ?? []) as Row[];
  const row = editing === "new" ? null : editing;
  const fields = editing === "new" ? section.create : section.edit;

  async function run(action: () => Promise<unknown>, done: string) {
    setMessage("");
    try {
      await action();
      setEditing(null);
      setMessage(done);
      await client.invalidateQueries({ queryKey: ["admin", section.path] });
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "Something went wrong");
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void run(
      async () =>
        apiFetch(row ? `${section.path}/${row.id}` : section.path, z.unknown(), {
          method: row ? "PATCH" : "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(toBody(form, fields ?? [], row !== null)),
        }),
      "Saved.",
    );
  }

  function remove(target: Row) {
    const name = show(target.name ?? target.title ?? target.email ?? target.model_name);
    if (!window.confirm(`Delete "${name}"?`)) return;
    void run(
      () => apiFetch(`${section.path}/${target.id}`, z.null(), { method: "DELETE" }),
      "Deleted.",
    );
  }

  // The provider list is matched back to a row by name, since models report the name.
  const providers = useQuery({
    queryKey: ["options", "/api/v1/admin/models/providers"],
    queryFn: () => apiFetch("/api/v1/admin/models/providers?limit=100", optionsSchema),
    enabled: section.path === "/api/v1/admin/models",
  });
  const edit = (target: Row) =>
    setEditing({
      ...target,
      ...(target.provider
        ? { provider_id: providers.data?.find((p) => (p as Row).name === target.provider)?.id }
        : {}),
    });

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">{section.title}</h1>
        {section.create && (
          <button
            type="button"
            onClick={() => setEditing("new")}
            className="rounded-md border border-border bg-border px-4 py-2 text-sm"
          >
            Add
          </button>
        )}
      </div>
      {section.note && <p className="text-sm text-muted">{section.note}</p>}

      {editing && fields && (
        <form
          key={row?.id ?? "new"}
          onSubmit={save}
          className="flex flex-wrap items-end gap-3 rounded-md border border-border p-4 text-sm"
        >
          {fields.map((field) => (
            <Input key={field.name} field={field} row={row} />
          ))}
          <button className="rounded-md border border-border bg-border px-4 py-2">Save</button>
          <button type="button" onClick={() => setEditing(null)} className="px-3 py-2 underline">
            Cancel
          </button>
        </form>
      )}

      <p role="status" className="text-sm">
        {message}
      </p>
      {list.error && <p className="text-sm text-red-600">{list.error.message}</p>}
      {list.isSuccess && rows.length === 0 && <p className="text-sm text-muted">Nothing yet.</p>}

      {rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border">
                {section.columns.map(([key, label]) => (
                  <th key={key} className="py-2 pr-4">
                    {label}
                  </th>
                ))}
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((item) => {
                const mutable = section.editable?.(item) ?? true;
                return (
                  <tr key={item.id} className="border-b border-border align-top">
                    {section.columns.map(([key]) => (
                      <td key={key} className="max-w-xs break-words py-2 pr-4">
                        {show(item[key])}
                      </td>
                    ))}
                    <td className="space-x-3 whitespace-nowrap py-2 text-right">
                      {section.edit && mutable && (
                        <button type="button" onClick={() => edit(item)} className="underline">
                          Edit
                        </button>
                      )}
                      {section.remove && mutable && (
                        <button type="button" onClick={() => remove(item)} className="underline">
                          Delete
                        </button>
                      )}
                      {section.action?.when(item) && (
                        <button
                          type="button"
                          className="underline"
                          onClick={() =>
                            void run(
                              () =>
                                apiFetch(section.action!.path(item), z.unknown(), {
                                  method: "POST",
                                }),
                              "Started.",
                            )
                          }
                        >
                          {section.action.label}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {list.hasNextPage && (
        <button type="button" onClick={() => void list.fetchNextPage()} className="text-sm underline">
          Load more
        </button>
      )}
    </div>
  );
}
