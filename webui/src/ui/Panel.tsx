export function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="card screen-section" aria-label={title}>
      <h2 className="card-title">{title}</h2>
      {children}
    </section>
  );
}

export function Field(props: { label: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  const { label, ...input } = props;
  return (
    <label className="field">
      <span>{label}</span>
      <input {...input} />
    </label>
  );
}
