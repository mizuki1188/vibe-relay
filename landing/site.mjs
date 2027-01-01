/**
 * Where the code and the site live. In GitHub Actions both come from the workflow,
 * so a fork links to itself. For local builds change the name here.
 */
const repository = process.env.GITHUB_REPOSITORY || "mizuki1188/vibe-relay";
const [owner, name] = repository.split("/");

export const REPO = `https://github.com/${repository}`;
export const RELEASES = `${REPO}/releases/latest`;

/** Full address of the site. On GitHub Pages it usually has a folder: https://owner.github.io/vibe-relay/. */
export const SITE = new URL(`${(process.env.SITE_URL || `https://${owner}.github.io/${name}`).replace(/\/+$/, "")}/`);
