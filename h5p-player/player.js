const exercise = new URLSearchParams(location.search).get("id") || "";
const statusText = document.getElementById("status");

async function play() {
  if (!/^[a-z0-9][a-z0-9-]{0,63}$/.test(exercise)) {
    statusText.textContent = "Некорректный идентификатор упражнения.";
    return;
  }

  try {
    await new H5PStandalone.H5P(document.getElementById("exercise"), {
      h5pJsonPath: "/activities/" + exercise,
      frameJs: "/runtime/frame.bundle.js",
      frameCss: "/runtime/styles/h5p.css",
    });
    statusText.hidden = true;
  } catch {
    statusText.textContent = "Не удалось загрузить упражнение. Проверьте, что оно опубликовано.";
  }
}

play();
