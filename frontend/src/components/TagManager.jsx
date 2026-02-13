import { useState } from "react";

export default function TagManager({ jobId, jobTags, allTags, onAdd, onRemove, onCreate }) {
  const [open, setOpen] = useState(false);
  const [newTagName, setNewTagName] = useState("");

  const available = allTags.filter(
    (t) => !jobTags.some((jt) => jt.id === t.id)
  );

  const handleCreate = async () => {
    if (!newTagName.trim()) return;
    await onCreate(newTagName.trim());
    setNewTagName("");
  };

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {jobTags.map((t) => (
        <span
          key={t.id}
          className="inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded-full"
          style={{ backgroundColor: t.color + "30", color: t.color }}
        >
          {t.name}
          <button
            onClick={() => onRemove(t.id)}
            className="hover:opacity-70 leading-none"
          >
            x
          </button>
        </span>
      ))}

      <div className="relative">
        <button
          onClick={() => setOpen(!open)}
          className="text-xs text-gray-400 hover:text-gray-700 px-2 py-0.5 border border-gray-300 rounded-full"
        >
          + tag
        </button>

        {open && (
          <div className="absolute z-10 mt-1 w-48 bg-white border border-gray-200 rounded-lg shadow-lg p-2">
            {available.map((t) => (
              <button
                key={t.id}
                onClick={() => {
                  onAdd(t.id);
                  setOpen(false);
                }}
                className="w-full text-left text-sm text-gray-700 hover:bg-gray-100 px-2 py-1 rounded flex items-center gap-2"
              >
                <span
                  className="w-2 h-2 rounded-full"
                  style={{ backgroundColor: t.color }}
                />
                {t.name}
              </button>
            ))}
            <div className="flex gap-1 mt-1 pt-1 border-t border-gray-200">
              <input
                value={newTagName}
                onChange={(e) => setNewTagName(e.target.value)}
                placeholder="New tag"
                className="flex-1 bg-gray-50 border border-gray-300 rounded px-2 py-1 text-xs text-gray-900 placeholder-gray-400 focus:outline-none"
                onKeyDown={(e) => e.key === "Enter" && handleCreate()}
              />
              <button
                onClick={handleCreate}
                className="text-xs text-blue-600 hover:text-blue-700 px-2"
              >
                Add
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
