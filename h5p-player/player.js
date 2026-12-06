const exercise = new URLSearchParams(location.search).get("id") || "";
const authored = new URLSearchParams(location.hash.slice(1)).get("activity");
const statusText = document.getElementById("status");

const trueFalseTemplate = "/activities/true-false";
const authoredContentPath = "/inline-h5p/content.json";

function escapeHtml(text) {
  const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  return text.replace(/[&<>"']/g, (character) => entities[character]);
}

function readAuthoredContent(text) {
  if (!text || text.length > 4096) throw new Error("Invalid activity");
  const { type, question, correct } = JSON.parse(text);
  if (
    type !== "true-false" ||
    typeof question !== "string" ||
    !question.trim() ||
    question.length > 500 ||
    typeof correct !== "boolean"
  ) {
    throw new Error("Invalid activity");
  }

  return {
    question: "<p>" + escapeHtml(question.trim()) + "</p>",
    correct: String(correct),
    behaviour: {
      enableRetry: true,
      enableSolutionsButton: true,
      enableCheckButton: true,
    },
    l10n: {
      trueText: "Верно",
      falseText: "Неверно",
      checkAnswer: "Проверить",
      showSolutionButton: "Показать ответ",
      tryAgain: "Повторить",
      wrongAnswerMessage: "Неверно",
      correctAnswerMessage: "Верно",
      score: "Баллы: @score из @total",
      scoreBarLabel: "Баллы: :num из :total",
    },
  };
}

async function mountPlayer(options) {
  await new H5PStandalone.H5P(document.getElementById("exercise"), {
    frameJs: "/runtime/frame.bundle.js",
    frameCss: "/runtime/styles/h5p.css",
    ...options,
  });
}

async function playAuthored(content) {
  // The pinned standalone runtime fetches a content.json URL. Only this
  // synthetic path is handled in memory on the isolated player page.
  const fetchOriginal = window.fetch;
  window.fetch = (input, options) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin === location.origin && url.pathname === authoredContentPath) {
      return Promise.resolve(new Response(JSON.stringify(content), {
        headers: { "Content-Type": "application/json" },
      }));
    }
    return fetchOriginal.call(window, input, options);
  };
  try {
    await mountPlayer({
      h5pJsonPath: trueFalseTemplate,
      contentJsonPath: "/inline-h5p",
    });
  } finally {
    window.fetch = fetchOriginal;
  }
}

async function play() {
  if (authored === null && !/^[a-z0-9][a-z0-9-]{0,63}$/.test(exercise)) {
    statusText.textContent = "Некорректный идентификатор упражнения.";
    return;
  }

  try {
    if (authored === null) {
      await mountPlayer({ h5pJsonPath: "/activities/" + exercise });
    } else {
      await playAuthored(readAuthoredContent(authored));
    }
    statusText.hidden = true;
  } catch {
    statusText.textContent = authored === null
      ? "Не удалось загрузить упражнение. Проверьте, что оно опубликовано."
      : "Не удалось открыть упражнение «Верно / неверно». Проверьте настройку шаблона H5P.";
  }
}

play();
