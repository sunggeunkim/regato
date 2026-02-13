import ClipCard from "./ClipCard";

export default function ClipList({ clips, jobId }) {
  return (
    <div className="mt-8">
      <h2 className="text-2xl font-bold text-gray-900 mb-4">
        Generated Clips ({clips.length})
      </h2>
      <div className="space-y-6">
        {clips.map((clip) => (
          <ClipCard key={clip.index} clip={clip} jobId={jobId} />
        ))}
      </div>
    </div>
  );
}
