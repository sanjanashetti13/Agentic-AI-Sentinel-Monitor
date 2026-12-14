import type { ItemLink } from "../types";

function isWebLink(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export function ItemLinks({
  links,
  heading = "New items",
}: {
  links: ItemLink[] | null | undefined;
  heading?: string;
}) {
  const safe = (links ?? []).filter((link) => isWebLink(link.url));
  if (safe.length === 0) {
    return null;
  }
  return (
    <div className="item-links">
      <p className="item-links-heading">{heading}</p>
      <ul>
        {safe.map((link) => (
          <li key={link.url}>
            <a href={link.url} target="_blank" rel="noopener noreferrer">
              {link.title || link.url}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}
