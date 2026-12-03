// Modulul de intrare al Worker-ului: runtime-ul ia orice export al lui drept punct de intrare, deci aici stau
// numai handler-ul `scheduled` și clasa Durable Object-ului. Codul și constantele: worker/dispecer.mjs.
export { default, Stare } from "./dispecer.mjs";
