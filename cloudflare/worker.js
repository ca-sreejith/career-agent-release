export default {
  async scheduled(controller, env) {
    if (!env.GITHUB_TOKEN) throw new Error("GITHUB_TOKEN secret missing");
    const target = env.GITHUB_REPOSITORY;
    if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(target || "")) throw new Error("Repository not configured");
    const response = await fetch(
      "https://api.github.com/repos/" + target + "/actions/workflows/career-publish.yml/dispatches",
      {
        method: "POST",
        headers: {
          Authorization: "Bearer " + env.GITHUB_TOKEN,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2026-03-10",
          "Content-Type": "application/json",
          "User-Agent": "Career-Scheduler"
        },
        body: JSON.stringify({ ref: "main", inputs: { mode: "publish" } })
      }
    );
    if (!response.ok) throw new Error("GitHub dispatch failed: HTTP " + response.status);
    console.log("GitHub accepted career publish dispatch", response.status);
  },
  async fetch() {
    return new Response("Not found", { status: 404 });
  }
};
