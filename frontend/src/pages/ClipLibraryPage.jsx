import { useState, useEffect, useCallback } from "react";
import Navbar from "../components/Navbar";
import ClipCard from "../components/ClipCard";
import { searchClips, listProjects, listTags } from "../api";

export default function ClipLibraryPage() {
  const [clips, setClips] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const perPage = 20;

  // Filters
  const [search, setSearch] = useState("");
  const [projectId, setProjectId] = useState("");
  const [tagId, setTagId] = useState("");
  const [platform, setPlatform] = useState("");
  const [sortBy, setSortBy] = useState("date");
  const [sortOrder, setSortOrder] = useState("desc");

  // Filter options
  const [projects, setProjects] = useState([]);
  const [tags, setTags] = useState([]);

  useEffect(() => {
    listProjects({ scope: "all" }).then((d) => setProjects(d.projects || []));
    listTags().then((d) => setTags(d.tags || []));
  }, []);

  const fetchClips = useCallback(async () => {
    const data = await searchClips({
      search: search || undefined,
      projectId: projectId || undefined,
      tagId: tagId || undefined,
      platform: platform || undefined,
      sortBy,
      sortOrder,
      page,
      perPage,
    });
    setClips(data.clips || []);
    setTotal(data.total || 0);
  }, [search, projectId, tagId, platform, sortBy, sortOrder, page]);

  useEffect(() => {
    fetchClips();
  }, [fetchClips]);

  // Reset to page 1 when filters change
  useEffect(() => {
    setPage(1);
  }, [search, projectId, tagId, platform, sortBy, sortOrder]);

  const totalPages = Math.ceil(total / perPage);

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-6xl mx-auto px-4 py-8">
        <h1 className="text-2xl font-bold text-gray-900 mb-6">Clip Library</h1>

        {/* Filter Bar */}
        <div className="bg-white border border-gray-200 rounded-lg p-4 mb-6 space-y-3">
          <div className="flex flex-wrap gap-3">
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search by title or description..."
              className="flex-1 min-w-48 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500"
            />
            <select
              value={projectId}
              onChange={(e) => setProjectId(e.target.value)}
              className="text-sm bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-700 focus:outline-none focus:border-blue-500"
            >
              <option value="">All projects</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            <select
              value={tagId}
              onChange={(e) => setTagId(e.target.value)}
              className="text-sm bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-700 focus:outline-none focus:border-blue-500"
            >
              <option value="">All tags</option>
              {tags.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
            <select
              value={platform}
              onChange={(e) => setPlatform(e.target.value)}
              className="text-sm bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-700 focus:outline-none focus:border-blue-500"
            >
              <option value="">All platforms</option>
              <option value="universal">Universal</option>
              <option value="instagram">Instagram</option>
              <option value="youtube">YouTube</option>
              <option value="tiktok">TikTok</option>
            </select>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-xs text-gray-500">Sort by:</span>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500"
            >
              <option value="date">Date</option>
              <option value="virality">Virality Score</option>
              <option value="duration">Duration</option>
            </select>
            <button
              type="button"
              onClick={() => setSortOrder(sortOrder === "desc" ? "asc" : "desc")}
              className="text-sm text-gray-500 hover:text-gray-700"
            >
              {sortOrder === "desc" ? "Newest first" : "Oldest first"}
            </button>
            <span className="text-xs text-gray-400 ml-auto">
              {total} clip{total !== 1 ? "s" : ""} found
            </span>
          </div>
        </div>

        {/* Results */}
        <div className="space-y-6">
          {clips.map((clip) => (
            <ClipCard key={clip.id} clip={clip} jobId={clip.job_id} />
          ))}
          {clips.length === 0 && (
            <p className="text-center text-gray-400 py-12">
              No clips found. Try adjusting your filters.
            </p>
          )}
        </div>

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="flex items-center justify-center gap-2 mt-8">
            <button
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page === 1}
              className="text-sm px-3 py-1.5 rounded bg-gray-100 hover:bg-gray-200 text-gray-700 disabled:opacity-50"
            >
              Previous
            </button>
            <span className="text-sm text-gray-500">
              Page {page} of {totalPages}
            </span>
            <button
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page === totalPages}
              className="text-sm px-3 py-1.5 rounded bg-gray-100 hover:bg-gray-200 text-gray-700 disabled:opacity-50"
            >
              Next
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
