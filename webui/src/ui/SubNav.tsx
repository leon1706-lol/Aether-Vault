/** Views of one screen. */
export function SubNav<T extends string>({ label, views, value, onChange }: {
  label: string;
  views: readonly (readonly [T, string])[];
  value: T;
  onChange: (view: T) => void;
}) {
  return (
    <div className="tab-bar" role="tablist" aria-label={label}>
      {views.map(([id, name]) => (
        <button key={id} type="button" role="tab" aria-selected={value === id}
          className={`tab-btn${value === id ? " active" : ""}`} onClick={() => onChange(id)}>
          {name}
        </button>
      ))}
    </div>
  );
}
