# From a Suspiciously Perfect Model to Real Edge AI: My REHS Experience

When I joined the Research Experience for High School Students program at the San Diego Supercomputer Center, I expected to learn how artificial intelligence models were trained.

Instead, I learned something more valuable:

> Good engineering is not about producing the most impressive number. It is about building a system you can trust.

My work focused on **AI at the edge**—running machine-learning models directly on compact hardware rather than relying entirely on cloud computing. Edge AI matters when a system needs low latency, limited network dependence, lower power consumption, or reliable onboard processing. Those constraints appear in robotics, autonomous vehicles, satellites, and spacecraft.

Over the course of the program, I worked through nearly the entire development pipeline of an edge-computing system:

- collecting and labeling data;
- training a computer-vision model;
- evaluating its accuracy;
- identifying and correcting data leakage;
- exporting the model to ONNX;
- compiling it for specialized hardware;
- and deploying it to a Raspberry Pi 5 with a Hailo AI accelerator.

What began as an object-detection project ultimately became a lesson in research integrity, hardware-aware software development, and systems engineering.

---

## Building a Bike-Sign Detector

Our first goal was to create a computer-vision model capable of detecting a bicycle sign in real time.

We began by gathering images and labeling the location of each sign using Label Studio. Although labeling sounds straightforward, the quality of a model depends heavily on the quality of its dataset. Bounding boxes must be consistent, images must represent realistic conditions, and the training and validation sets must remain properly separated.

Because the bicycle sign had a visually distinctive color, I developed an HSV-based segmentation and labeling pipeline to automate part of the process. HSV, or hue, saturation, and value, made it easier to isolate the sign from the surrounding environment than a basic RGB threshold would have.

From 154 original images, we generated 18 augmentations per image, creating a training set of 2,772 images. We also prepared a separate validation set to evaluate how well the model performed on data it had supposedly never seen.

We then trained an Ultralytics YOLO26n object-detection model. YOLO was a good fit because it is designed for fast object detection and can eventually be deployed on constrained hardware.

At first, the results looked incredible.

The model achieved an **mAP50 of 0.995**.

That should have been exciting.

Instead, it made me suspicious.

---

## When a Great Result Is Actually a Warning

An mAP50 score of 0.995 suggested that the model was almost perfect. However, the dataset was relatively small, and real computer-vision problems are rarely that clean.

Rather than immediately accepting the result, I began examining the evaluation process.

I discovered that augmented versions of the same original images had entered both the training and validation sets.

Technically, the files were different. One image might have been rotated, brightened, cropped, or otherwise transformed. However, the underlying visual content remained nearly identical.

The model was not truly generalizing to unseen situations. It was being tested on modified versions of images it had already encountered.

This was **data leakage**.

The experience taught me that a model can produce an impressive metric while still failing to answer the question the experiment was intended to test.

I rebuilt the validation procedure using **64 held-out, visually distinct images with no original-image overlap between the training and validation sets**.

The corrected model initially achieved an mAP50 of **0.895** during a test on Google Colab. We then moved the training process to UC San Diego's DataHub GPU cluster, where another run achieved **0.911**. After further optimization, the final model reached **0.955**.

The progression was:

> **0.995 → 0.895 → 0.911 → 0.955**

The first number was the highest, but the last number was far more meaningful.

The 0.995 result reflected a flaw in the evaluation pipeline. The 0.955 result represented genuine improvement on a clean validation set.

That distinction became one of the most important lessons of the entire experience:

> The best result is not always the largest number. It is the result you can defend.

---

## Using the DataHub GPU Cluster

One of the most exciting parts of the program was gaining access to UC San Diego's DataHub GPU cluster.

Before REHS, most of my computing experience involved running programs locally or through services such as Google Colab. Working with a shared computing cluster introduced a different type of engineering environment.

I had to think about:

- compute-resource allocation;
- file and dataset organization;
- software environments;
- training configurations;
- reproducibility;
- and the difference between testing a workflow and running an optimized experiment.

The cluster did not magically improve the model. It gave us the resources to perform more controlled and computationally demanding experiments. The quality of the result still depended on the quality of our methodology.

This was another systems lesson: more powerful hardware cannot compensate for a flawed experimental design.

---

## From a Trained Model to Edge Hardware

Training the model was only part of the project. Our larger goal was to make it run on an edge device.

A model running in a notebook is not yet an embedded system. To deploy it, the model must be converted into formats understood by the target hardware, compiled using the appropriate toolchain, transferred to the device, and integrated with an inference pipeline.

We first exported the trained YOLO model into **ONNX**, or Open Neural Network Exchange, format. ONNX acts as an intermediate representation that allows models to move between machine-learning frameworks and deployment environments.

The pipeline appeared simple:

> **YOLO model → ONNX → HEF → Raspberry Pi 5 + AI HAT**

However, the step between ONNX and HEF became one of the most difficult parts of the project.

To run the model on the Hailo-8 accelerator, we needed to use the **Hailo DataFlow Compiler**, or DFC, to convert the ONNX model into a **Hailo Executable Format file**, commonly called an HEF.

On paper, this looked like a normal file conversion.

In practice, it required coordinating an entire stack of software versions, dependencies, model representations, and hardware requirements.

---

## Wrestling With the DataFlow Compiler

The DataFlow Compiler process taught me that deployment is not a final button pressed after training. It is a separate engineering challenge.

### Finding the Correct DFC Wheel

The first problem was installing a version of the DataFlow Compiler that actually supported our Hailo-8 target.

My initial assumption was that the newest available package would be the best choice. That assumption was wrong.

Some newer Python wheels lacked the tools or compatibility needed to produce an HEF for the particular Hailo-8 hardware used by our Raspberry Pi AI HAT. A package could be newer while still being less useful for our target.

We had to investigate different wheel versions, compare their available tooling, and locate a release that retained the required Hailo-8 compilation support.

This produced a lesson that extended far beyond this specific compiler:

> In hardware-specific development, the newest software is not automatically the correct software.

The compiler version, Python environment, supporting libraries, model format, and accelerator architecture all had to agree with one another.

### Downgrading Dependencies

Even after finding an appropriate DFC wheel, the environment still did not work immediately.

Several installed dependencies were newer than the versions expected by the compiler. These version differences caused compatibility problems that prevented the toolchain from operating correctly.

Usually, software installation is described as a process of upgrading packages. In this case, we sometimes had to do the opposite.

We had to **downgrade specific dependencies** to versions compatible with the DFC.

That required:

1. reading error messages carefully;
2. identifying which library introduced the incompatibility;
3. researching which versions were supported;
4. reinstalling packages in controlled combinations;
5. rebuilding the environment;
6. and rerunning the compilation process to determine whether the change solved the problem.

A package could work perfectly in the training environment while still being incompatible with the deployment environment.

This made it clear that our pipeline did not consist of one universal Python setup. It contained several environments with different requirements:

- the environment used to train the YOLO model;
- the environment used to export the model to ONNX;
- the environment used to run the DataFlow Compiler;
- and the Raspberry Pi environment used to execute the final HEF.

A change that fixed one stage could break another.

### Parsing the ONNX Graph

Once the software environment was stable, the DFC had to translate the ONNX model into Hailo's internal representation.

At this stage, the compiler examined the model's:

- layers;
- tensor dimensions;
- operations;
- input structure;
- output structure;
- and preprocessing requirements.

This revealed another important difference between training and deployment.

A model can be valid in its original framework and export successfully to ONNX while still containing operations or configurations that a particular accelerator cannot directly support.

The model therefore had to satisfy multiple levels of compatibility:

1. it had to work in the original training framework;
2. it had to export correctly to ONNX;
3. its ONNX graph had to be understood by the DFC;
4. and its operations had to map onto the Hailo-8 architecture.

Passing one stage did not guarantee that the next stage would work.

### Optimization and Quantization

The Hailo accelerator does not simply execute the original floating-point training model exactly as a desktop GPU would.

The DFC must optimize the network for the accelerator's architecture and convert its numerical representation into a form that can execute efficiently on the hardware.

This process includes **quantization**.

Quantization reduces the numerical precision used by the model so that it can run more efficiently on specialized hardware. However, reducing precision can also affect accuracy, so the process must be guided by representative calibration data.

The calibration images help the compiler estimate the numerical ranges produced throughout the model. Those estimates influence how the model is converted for hardware execution.

This introduced another important lesson:

> Deployment has its own data requirements.

The final model's performance depended not only on the data used during training, but also on the data used to calibrate and optimize it for the accelerator.

A poorly selected calibration set could cause the hardware-optimized model to behave differently from the original ONNX model. The HEF therefore needed to be tested rather than assumed to be identical to the training model.

### Compiling the HEF

After the model had been parsed, optimized, and quantized, the DFC could finally compile it into an HEF.

The full process involved:

1. training the YOLO26n model;
2. exporting it to ONNX;
3. finding a DFC wheel compatible with Hailo-8;
4. constructing a compatible Python environment;
5. downgrading conflicting dependencies;
6. parsing the ONNX model graph;
7. confirming input dimensions and preprocessing;
8. checking whether the model's operations were supported;
9. optimizing and quantizing the network;
10. compiling the model into an HEF;
11. transferring the HEF to the Raspberry Pi;
12. and validating inference on the AI HAT.

Several of these steps required multiple attempts.

An error could come from:

- the model;
- an unsupported graph operation;
- an incompatible package version;
- a missing compiler component;
- a wheel built for a different target;
- or a mismatch between the host environment and the accelerator.

The process often felt less like following a tutorial and more like tracing failures across a complicated system.

That difficulty was exactly what made it valuable.

---

## Running the Model on the Raspberry Pi

Once the HEF was generated, we transferred it to a Raspberry Pi 5 equipped with an AI HAT containing the Hailo accelerator.

Seeing the model run on the device changed how I thought about machine learning.

Before deployment, I could think of the project as a model that accepted an image and returned a bounding box.

After deployment, I saw the larger system:

- the camera produced an image stream;
- the Raspberry Pi handled the application logic;
- the Hailo accelerator performed inference;
- the HEF defined how the network ran on that hardware;
- preprocessing converted camera frames into the expected input;
- postprocessing interpreted the network output;
- and the application displayed the resulting detections.

Every layer had to work.

The complete pipeline was:

> **Images → Labeling → Dataset → YOLO training → ONNX export → DFC optimization and compilation → HEF → Raspberry Pi 5 + Hailo AI HAT → Real-time detection**

A failure at any interface could prevent the whole system from operating.

The model was only one component.

---

## Learning to Question My Own Results

The most important moment of the experience was not reaching an mAP50 of 0.955.

It was deciding not to trust the original 0.995.

It would have been easy to present the highest score and move on. Instead, the suspicious result forced me to investigate the system that produced it.

That process changed my understanding of research.

Research is not about defending your first conclusion. It is about trying to prove yourself wrong before someone else has to.

Engineering is similar. A system is not reliable because one component appears successful. It is reliable only when the assumptions, interfaces, tests, and measurements behind it are trustworthy.

That lesson now influences how I approach other projects. Whether I am working with embedded hardware, aerospace systems, cybersecurity, or controls, I ask:

- What assumptions am I making?
- What is the system actually measuring?
- Could the test itself be misleading?
- Would the system still work outside the conditions in which I built it?
- Can I explain not only the result, but why the result should be trusted?

---

## More Than an AI Course

REHS was valuable because it was not simply a structured course in which every step had a predetermined answer.

The project required us to work through ambiguity.

We had to:

- build and clean a dataset;
- choose evaluation methods;
- troubleshoot software;
- use unfamiliar computing infrastructure;
- investigate suspicious results;
- navigate dependency conflicts;
- compile for specialized hardware;
- and determine whether the final system was actually valid.

I entered the program expecting to learn how to train an object-detection model.

I left with experience in:

- computer vision;
- dataset construction;
- automated labeling;
- data augmentation;
- model validation;
- data-leakage detection;
- GPU-cluster computing;
- ONNX model export;
- hardware-aware optimization;
- quantization and calibration;
- dependency management;
- accelerator-specific compilation;
- and edge-AI deployment.

More importantly, I left with a clearer understanding of the kind of engineer I want to become.

I am most interested in the point where software, hardware, and physical systems meet.

A model does not operate alone. Neither does a compiler, accelerator, sensor, or embedded computer. Each component matters because of how it interacts with everything around it.

The suspicious model score, the clean validation set, the GPU cluster, the incompatible wheels, the downgraded dependencies, the ONNX graph, the DataFlow Compiler, the HEF, and the Raspberry Pi were not separate experiences.

They were parts of one system.

**It is all about the system.**