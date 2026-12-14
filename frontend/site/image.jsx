export default function Image({ src, unoptimized, ...props }) {
  return <img src={"." + src} {...props} />;
}
