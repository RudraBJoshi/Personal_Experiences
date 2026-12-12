# From AP CSP Pseudocode to a Full Programming Ecosystem

Link: (https://rudrabjoshi.github.io/portfolio/pseudocode-runner/)[https://rudrabjoshi.github.io/portfolio/pseudocode-runner/]

When I was learning AP Computer Science Principles, much of the experience felt centered around multiple-choice questions.

I understood why the questions existed, but I did not feel like I was actually learning how to code. Programming is not supposed to be only about recognizing the correct answer. It is about building something, running it, seeing what breaks, debugging it, and gradually improving it.

That frustration became the starting point for my pseudocode runner.

My original idea was simple:

> What if students stopped only answering questions about pseudocode and actually built programs with what they had learned?

At first, I was also building the runner for myself. I wanted a better way to understand how College Board pseudocode actually behaved. Recreating the language forced me to understand assignments, loops, lists, conditionals, and procedures much more deeply than memorizing rules ever could.

By the end of the process, I earned a 5 on the AP CSP exam. More importantly, I learned the material by building the system that executed it.

## Starting With College Board Pseudocode

The first version was essentially a carbon copy of College Board pseudocode.

It supported the familiar syntax students see in AP CSP, including variables, conditionals, loops, lists, procedures, input, and output. The goal was not initially to create a new language. I simply wanted students to be able to type the pseudocode they were studying and watch it run.

Even that basic version changed the learning experience.

Instead of looking at a code segment and predicting what it might do, students could edit it, execute it, and immediately see the result. They could make mistakes and learn from them instead of only being told whether an answer choice was correct.

However, I quickly realized that plain text output was not enough. I wanted students to build programs that felt more interactive.

## Adding Tile Maps

The first feature that made the project feel unique was the tile-map system.

College Board pseudocode sometimes uses simple robot-grid questions, but those environments are normally fixed. The student is given a preset map and asked to determine what a robot will do.

I wanted students to create their own maps instead.

My first attempt included 20 preset tile maps. Students could place a character inside one of the maps and write movement logic to navigate through it.

That worked, but it was still restrictive. Users could select maps, but they could not truly design them.

I replaced the preset-only approach with matrix-based map generation. A map could now be represented as a two-dimensional list, with values determining which spaces were open and which contained walls.

This allowed users to create maps of almost any layout.

I then added character and goal spawners so users could define an exact starting point and destination. Instead of solving a fixed problem, students could design their own challenge and then write the logic required to solve it.

The project was no longer only a pseudocode runner. It was becoming a small game-building environment.

## Making It Feel Like a Real Development Tool

Functionally, the program was improving, but visually it was a mess.

The editor, map, controls, and output all competed for space. Whenever I fixed one part of the layout, another section became disproportionate. Expanding the editor might compress the map. Adjusting the output panel could make the controls look uneven. Adding a new feature often created another formatting problem.

Beautifying the application became a major project by itself.

I added color, animations, and a full VS Code-inspired interface. The goal was to make the environment feel more like a real development tool than a school worksheet.

This redesign was not only cosmetic. A complicated application can become unusable if its features are not organized clearly. I had to think about how every component affected the rest of the system.

That process taught me that interface design is also a systems problem.

## Adding Quality-of-Life Features

Once the main interface was working, I started adding tools that would make the runner easier for beginners to use.

I created a syntax cheat sheet so students would not need to constantly search for the correct pseudocode structure.

I also added preset code blocks that users could insert into the editor. These gave beginners a starting point for common structures without writing every line from memory.

Then I added local storage.

At first, local storage allowed users to preserve values and programs inside the browser. Eventually, I extended it so tile maps could also be saved.

This was the beginning of the runner becoming a more complete environment rather than a temporary webpage.

## Building a GUI Map Editor

Although matrix-based maps were flexible, they were not especially beginner-friendly.

A student who was still learning lists might find it difficult to manually format a large two-dimensional matrix without making mistakes.

To solve that problem, I built a graphical map editor.

Users could visually place walls, open spaces, characters, and goals. The interface would then generate the corresponding matrix automatically.

This created two paths for using the same system.

Students who wanted to practice list and matrix formatting could create maps directly in code. Students who only wanted to design a level could use the graphical editor.

Both approaches produced the same underlying structure.

## Turning the Runner Into an Ecosystem

As the project grew, I started thinking beyond individual features.

I wanted the language to be expandable without placing every possible function directly into the main interpreter. That led to the package system.

I created a `PKG` import structure that allowed JavaScript modules to register additional functions inside the pseudocode environment.

A program could import a package and gain access to new capabilities while keeping the core language relatively simple.

This turned the runner into an extensible ecosystem.

The initial packages included areas such as math, statistics, strings, graphics, Arduino-related functions, and MicroBit-related functions.

The package system also introduced a larger long-term idea.

At first, packages were written in JavaScript because JavaScript powered the browser environment. However, if enough foundational functions exist, future packages could potentially be written in the pseudocode language itself.

That would allow the ecosystem to begin partially building on top of its own language.

## Creating the `.fpc` File Format

Once programs could depend on packages and contain larger projects, plain text files no longer felt sufficient.

I created the `.fpc` file format to preserve more than source code.

An `.fpc` file stores the original program along with structured metadata. This can include information about the engine version, language rules, package dependencies, timestamps, authorship, line count, and an integrity checksum.

The format is designed to preserve the source code without modifying it while still providing compatibility and validation information.

When a file is opened, the runner can detect issues such as:

- an incompatible engine version;
- mismatched metadata;
- a changed line count;
- an invalid checksum;
- unknown or outdated package information;
- differences between the file’s expected language configuration and the current runner.

Most of these issues produce warnings rather than immediately blocking the file. The goal is to preserve user work while still explaining possible compatibility problems.

The `.fpc` system made the runner feel less like a webpage and more like its own programming environment.

## Virtual Arduino and Virtual MicroBit

The next stage was experimenting with embedded systems.

I wanted to see whether the same pseudocode program could target different hardware platforms. Before generating physical code, I created Virtual Arduino and Virtual MicroBit environments.

These were not full electrical circuit simulators. They were software execution targets designed to imitate the behavior needed by the translated programs.

Each virtual target had to maintain its own:

- variables;
- procedures;
- scopes;
- loops;
- conditionals;
- lists;
- robot position;
- direction;
- sensor behavior;
- output;
- execution state.

This was one of the most difficult parts of the project.

A program could parse correctly and work in the main browser interpreter but still fail at runtime in a virtual target. Small differences in scope handling, state updates, or AST execution could cause one environment to behave differently from another.

The Virtual Arduino and Virtual MicroBit systems originally existed mainly to test the translation pipeline. Once they began working, I realized they could also be useful for students who did not own physical hardware.

Instead of removing them after testing, I kept them as part of the full environment.

## Generating Physical Embedded Code

After the virtual targets, I moved toward physical code generation.

For Arduino, the runner could generate complete `.ino` files. The generated code included the structure needed to control motors, read ultrasonic sensors, process movement commands, and execute the original pseudocode logic on an embedded platform.

I also created a MicroBit compiler designed for Cutebot robots. It translated the same high-level pseudocode concepts into the MicroPython-based code required by that platform.

This created a shared pipeline:

```text
Pseudocode source
        ↓
Tokenizer
        ↓
Parser
        ↓
Abstract syntax tree
        ↓
Browser interpreter / Virtual target / Embedded compiler
        ↓
Arduino C++ or MicroBit MicroPython
```

The same source language could therefore be interpreted in the browser, executed in a virtual environment, or translated toward physical hardware.

I did not have access to the required Arduino and Cutebot hardware, so I could not fully validate the generated programs on the physical devices.

That is an important limitation of the current project. The virtual targets and generated files exist, but the hardware paths still require real-device testing.

## What the Project Became

What I am most proud of is not one individual technical feature.

It is that a beginner can use the basics of programming to build something that feels real.

A student who only understands variables, conditions, loops, lists, and procedures can create interactive programs with a level of complexity they might normally associate with Python.

They do not need to wait until they have learned an entire programming language before becoming a creator.

The environment lets students learn the fundamentals by using them.

That was the original purpose of the project:

> Do not only memorize how code works. Build something and discover how it works.

## Bringing It to OpenCodingSociety

I eventually mounted a version of the runner onto OpenCodingSociety.

The OpenCodingSociety version is intentionally stripped down. It focuses on the core experience of writing pseudocode and viewing its output.

It does not currently include:

- the Virtual Arduino environment;
- the Virtual MicroBit environment;
- the full VS Code-inspired interface;
- the broader visual and embedded-system tools.

The standalone version is the complete development environment, while the OpenCodingSociety version acts as a lightweight coding tool inside a larger educational platform.

The two versions currently operate on separate systems and have begun to develop differences. One of my next goals is to synchronize their shared language engine so I do not need to implement the same improvements twice.

The interfaces can remain different because they serve different purposes, but the underlying language should stay consistent.

## From a Personal Project to a Classroom Tool

After building the platform, I pitched it to my computer science teacher.

He described it as incredible and agreed to use it with approximately 60 students during the next school year.

That will be the first large-scale classroom test of the project.

Until now, most development decisions have come from my own experience as a student and developer. Classroom use will provide something the project has not yet had: feedback from many students with different levels of programming experience.

That feedback will determine which features are intuitive, which are confusing, which bugs appear under real usage, and which parts of the platform actually improve learning.

The project started because I wanted a better way to understand pseudocode myself.

Now, it may become a way for an entire group of students to learn by building instead of memorizing.

## What Comes Next

The project is not finished.

My next priorities are:

- synchronizing the standalone and OpenCodingSociety language engines;
- collecting feedback from classroom use;
- improving the reliability of the virtual embedded targets;
- testing the Arduino and Cutebot output on physical hardware;
- continuing to expand the package ecosystem;
- simplifying the interface without removing its flexibility;
- refining the `.fpc` format as the platform evolves.

The most important next step, however, is seeing how real students use it.

A system can look complete from the developer’s perspective and still behave very differently once it reaches a classroom.

That is the next stage of this project: moving from something I built to teach myself into something that can help others learn.

## Final Reflection

This project began as a reaction to a learning method that did not work well for me.

I did not want computer science to feel like selecting answers about programs. I wanted it to feel like creating programs.

Building the runner taught me pseudocode, parsing, interpretation, interface design, file formats, modular architecture, browser storage, virtual execution, and embedded-code generation.

It also taught me something broader:

A learning tool becomes far more powerful when students are allowed to experiment.

When they can change the code, watch the result, break the program, and repair it, the language stops being an abstract set of rules.

It becomes a system they understand because they have used it.

And, as I have learned throughout this project:

> It is all about the system.
