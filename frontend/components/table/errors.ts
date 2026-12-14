export class TableError extends Error {
  constructor(
    public status: number,
    message: string,
    public retrySeconds?: number,
  ) {
    super(message);
  }
}
