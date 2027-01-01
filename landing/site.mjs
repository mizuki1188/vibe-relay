/**
 * Where the code and the site live. In GitHub Actions both come from the workflow,
 * so a fork links to itself. For local builds change the name here.
 */
const repository = process.env.GITHUB_REPOSITORY || "mizuki1188/vibe-relay";
const [owner, name] = repository.split("/");

export const REPO = `https://github.com/${repository}`;
export const RELEASES = `${REPO}/releases/latest`;

const address = process.env.SITE_URL || `https://${owner}.github.io/${name}`;

/**
 * Full address of the site: https://owner.github.io/vibe-relay/, or https://example.com/ with a domain of its own.
 * GitHub Pages reports such a domain as http until Enforce HTTPS is on, so the scheme is set here.
 */
export const SITE = new URL(`${address.replace(/^http:/, "https:").replace(/\/+$/, "")}/`);
