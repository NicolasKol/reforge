/** Notices for a URL that names something that does not exist. Pure; the views show the text. */

/** The dataset id in the URL, when it is not one of the known ids. */
export function datasetNotice(requested: string | null, known: readonly string[], shown: string): string | null {
  if (requested === null || known.includes(requested)) return null;
  return `Dataset "${requested}" does not exist; showing ${shown}.`;
}

/** The program and function in the URL, when the dataset has no such program or function. */
export function functionNotice(
  requestedProgram: string | null,
  requestedFunction: string | null,
  programs: readonly string[],
  functionIds: readonly string[],
  shownProgram: string,
): string | null {
  if (requestedProgram !== null && !programs.includes(requestedProgram)) {
    return `Program "${requestedProgram}" does not exist in this dataset; showing ${shownProgram}.`;
  }
  if (requestedFunction !== null && !functionIds.includes(requestedFunction)) {
    return `Function "${requestedFunction}" does not exist in ${shownProgram}; showing another function.`;
  }
  return null;
}
