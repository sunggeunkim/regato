export default function TagFilter({ tags, selectedTagId, onSelect }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {tags.map((t) => (
        <button
          key={t.id}
          onClick={() => onSelect(selectedTagId === t.id ? null : t.id)}
          className={`text-xs px-2.5 py-1 rounded-full border transition-colors ${
            selectedTagId === t.id
              ? "border-transparent"
              : "border-gray-700 hover:border-gray-600"
          }`}
          style={
            selectedTagId === t.id
              ? { backgroundColor: t.color + "30", color: t.color, borderColor: t.color + "50" }
              : { color: "#9ca3af" }
          }
        >
          {t.name}
        </button>
      ))}
    </div>
  );
}
