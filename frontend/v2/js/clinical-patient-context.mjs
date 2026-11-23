import { formatDate, h } from "./components.mjs";

export function clinicalPatientContext(patient, hasAllergyWarning = false) {
  const birthDate = formatDate(patient.date_of_birth, {
    day: "2-digit", month: "2-digit", year: "numeric", timeZone: "Europe/Rome",
  });
  return h("section", { className: "clinical-patient-context", "aria-label": "Paziente in carico" },
    h("strong", { text: patient.display_name }),
    h("span", { text: `Data di nascita: ${birthDate}` }),
    hasAllergyWarning ? h("span", { className: "clinical-patient-context__warning", text: "Allergia documentata" }) : null
  );
}
