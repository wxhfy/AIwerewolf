export function useRouter() {
  return {
    push: (href) => {
      location.hash = href;
    },
  };
}
export function useParams() {
  return { id: location.hash.slice("#/table/".length) };
}
export default function Link({ href, ...props }) {
  return <a href={"#" + href} {...props} />;
}
