-- Duet launcher. Start the paired Leaf reader or return to its focus pane.
rex.action({
  name = "duet_resume",
  title = "Duet: Resume Thinking in Systems",
  description = "Read the EPUB with synchronized audio and adjustable word emphasis.",
  category = "Leaf",
  keywords = "leaf audiobook meadows reading bionic",
  run = function()
    local result = rex.exec({os.getenv("HOME") .. "/.local/bin/duet"}, {timeout = 12})
    if not result.ok then error("Duet could not start: " .. result.stderr, 0) end
  end,
})
